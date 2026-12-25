from datetime import date, time, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import check_location, permissions_of, require, role_names, scoped_locations
from ..models import (ApprovalRecord, ChecklistInstance, ChecklistTask, ChecklistTemplate, Employee, EmployeeLocation, Location,
                      Shift, TaskAssignment, TaskCompletion, User)
from ..pagination import paginate, row
from ..permissions import MANAGER, STEWARD, SUPERVISOR
from ..services import approvers, checklists as engine
from ..services.checklists import DONE, OPEN, effective_status, overdue_after
from ..services.alerts import close_stale_alerts
from ..services.approvals import record_decision
from ..services.change_history import history
from ..services.notify import notify, notify_grouped, recipients
from ..services.scan import require_scan
from ..services.settings import get_setting
from ..services.starter import apply_starter
from ..services.work_area import enforce_work_area
from ..services.visibility import clean_titles, hidden_templates, may_see
from .uploads import is_valid_evidence

router = APIRouter(prefix="/api/checklists", tags=["checklists"])

FREQUENCIES = ("per_shift", "daily", "weekly", "custom")
TASK_FIELDS = ("id", "template_id", "description", "instructions", "shift_id", "assigned_role",
               "assigned_employee_id", "scheduled_time", "deadline_time", "weekdays", "priority", "requires_photo",
               "requires_reading", "requires_verification", "mandatory_for_checkout", "escalation_minutes",
               "active_from", "active_to", "active")


class TemplateIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    category: str = Field(min_length=2, max_length=60)
    location_id: int
    frequency: str = Field(pattern="^(per_shift|daily|weekly|custom)$")
    visible_to: list[str] | None = None  # job titles that see this checklist; empty or none means all
    approvers: list[int] | None = None  # people who approve it, any one of them; empty or none means everyone who may


class TemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    category: str | None = None
    frequency: str | None = Field(default=None, pattern="^(per_shift|daily|weekly|custom)$")
    active: bool | None = None
    visible_to: list[str] | None = None
    approvers: list[int] | None = None


class TaskIn(BaseModel):
    description: str = Field(min_length=3, max_length=300)
    instructions: str | None = None
    shift_id: int | None = None
    assigned_role: str | None = Field(default=None, pattern="^(steward|supervisor|manager)$")
    assigned_employee_id: int | None = None
    scheduled_time: time | None = None
    deadline_time: time | None = None
    weekdays: str = Field(default="0,1,2,3,4,5,6", pattern=r"^[0-6](,[0-6])*$")
    priority: str = Field(default="normal", pattern="^(low|normal|high|critical)$")
    requires_photo: bool = False
    requires_reading: bool = False
    requires_verification: bool = False
    mandatory_for_checkout: bool = True
    escalation_minutes: int | None = Field(default=None, ge=0)
    active_from: date | None = None
    active_to: date | None = None
    active: bool = True

    @model_validator(mode="after")
    def _times_and_dates(self):
        if self.active_from and self.active_to and self.active_to < self.active_from:
            raise ValueError("The task cannot end before it starts")
        if self.shift_id is None and self.scheduled_time and self.deadline_time and self.deadline_time <= self.scheduled_time:
            raise ValueError("The deadline must be later than the scheduled time")
        return self


class CompleteIn(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)
    reading: Decimal | None = None
    evidence_path: str | None = None
    late_reason: str | None = Field(default=None, max_length=500)  # required when the task is already overdue
    latitude: float | None = Field(default=None, ge=-90, le=90)  # where it was done; checked against the work area when one is set
    longitude: float | None = Field(default=None, ge=-180, le=180)
    accuracy: float | None = Field(default=None, ge=0, le=100000)


class VerifyIn(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class WaiveIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class AssignIn(BaseModel):
    employee_id: int


class GenerateIn(BaseModel):
    location_id: int


def _template_or_404(db: Session, template_id: int) -> ChecklistTemplate:
    template = db.get(ChecklistTemplate, template_id)
    if not template:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Template not found")
    return template


@router.get("/templates")
def list_templates(location_id: int | None = None, user: User = Depends(require("checklist.view")),
                   db: Session = Depends(get_db)):
    stmt = select(ChecklistTemplate)
    allowed = scoped_locations(user, db)
    if location_id is not None:
        check_location(user, db, location_id)
        stmt = stmt.where(ChecklistTemplate.location_id == location_id)
    elif allowed is not None:
        stmt = stmt.where(ChecklistTemplate.location_id.in_(allowed))
    out = []
    hidden = hidden_templates(db, user)
    for t in db.scalars(stmt.order_by(ChecklistTemplate.location_id, ChecklistTemplate.name)):
        if t.id in hidden:
            continue
        tasks = db.scalars(select(ChecklistTask).where(ChecklistTask.template_id == t.id).order_by(ChecklistTask.id))
        out.append({**row(t, "id", "name", "category", "location_id", "frequency", "active", "visible_to", "approvers"), "approver_names": approvers.names_of(db, t.approvers),
                    "tasks": [row(k, *TASK_FIELDS) for k in tasks]})
    return out


@router.post("/templates", status_code=201)
def create_template(body: TemplateIn, user: User = Depends(require("checklist.configure")),
                    db: Session = Depends(get_db)):
    check_location(user, db, body.location_id)
    _ensure_unique_name(db, body.location_id, body.name)
    template = ChecklistTemplate(**{**body.model_dump(), "visible_to": clean_titles(db, body.visible_to), "approvers": approvers.clean(db, body.approvers, approvers.CHECKLISTS)})
    db.add(template)
    db.flush()
    audit(db, user, "checklist.template_create", "checklist_template", template.id, None, body.model_dump())
    db.commit()
    return {**row(template, "id", "name", "category", "location_id", "frequency", "active", "visible_to", "approvers"), "approver_names": approvers.names_of(db, template.approvers)}


@router.put("/templates/{template_id}")
def update_template(template_id: int, body: TemplateUpdate, user: User = Depends(require("checklist.configure")),
                    db: Session = Depends(get_db)):
    template = _template_or_404(db, template_id)
    data = body.model_dump(exclude_unset=True)
    if "visible_to" in data:
        data["visible_to"] = clean_titles(db, data["visible_to"])
    if "approvers" in data:
        data["approvers"] = approvers.clean(db, data["approvers"], approvers.CHECKLISTS)
    if data.get("name"):
        _ensure_unique_name(db, template.location_id, data["name"], template.id)
    before = {k: getattr(template, k) for k in data}
    for key, value in data.items():
        setattr(template, key, value)
    audit(db, user, "checklist.template_update", "checklist_template", template.id, before, data)
    db.commit()
    return {**row(template, "id", "name", "category", "location_id", "frequency", "active", "visible_to", "approvers"), "approver_names": approvers.names_of(db, template.approvers)}


def _ensure_unique_name(db: Session, location_id: int, name: str, own_id: int | None = None) -> None:
    clash = select(ChecklistTemplate.id).where(ChecklistTemplate.location_id == location_id,
                                               func.lower(ChecklistTemplate.name) == " ".join(name.split()).lower())
    if own_id is not None:
        clash = clash.where(ChecklistTemplate.id != own_id)
    if db.scalar(clash):
        raise HTTPException(status.HTTP_409_CONFLICT, "A checklist with this name already exists at this location")


def _check_task_refs(db: Session, body: "TaskIn") -> None:
    if body.shift_id is not None and not db.get(Shift, body.shift_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown shift")
    if body.assigned_employee_id is not None and not db.get(Employee, body.assigned_employee_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown employee")


@router.get("/templates/{template_id}/history")
def template_history(template_id: int, user: User = Depends(require("checklist.configure")), db: Session = Depends(get_db)):
    """Who changed this checklist and its tasks, when, and from what to what: read from the audit log, newest first."""
    template = _template_or_404(db, template_id)
    task_ids = set(db.scalars(select(ChecklistTask.id).where(ChecklistTask.template_id == template.id)))
    return history(db, [("checklist_template", {template.id}), ("checklist_task", task_ids)])


@router.post("/templates/{template_id}/tasks", status_code=201)
def create_task(template_id: int, body: TaskIn, user: User = Depends(require("checklist.configure")),
                db: Session = Depends(get_db)):
    template = _template_or_404(db, template_id)
    _check_task_refs(db, body)
    task = ChecklistTask(template_id=template.id, **body.model_dump())
    db.add(task)
    db.flush()
    audit(db, user, "checklist.task_create", "checklist_task", task.id, None, body.model_dump(mode="json"))
    db.commit()
    return row(task, *TASK_FIELDS)


@router.put("/tasks/{task_id}")
def update_task(task_id: int, body: TaskIn, user: User = Depends(require("checklist.configure")),
                db: Session = Depends(get_db)):
    task = db.get(ChecklistTask, task_id)
    if not task:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    _check_task_refs(db, body)
    before = row(task, *TASK_FIELDS)
    for key, value in body.model_dump().items():
        setattr(task, key, value)
    audit(db, user, "checklist.task_update", "checklist_task", task.id,
          {k: str(v) for k, v in before.items()}, body.model_dump(mode="json"))
    db.commit()
    return row(task, *TASK_FIELDS)


@router.delete("/tasks/{task_id}")
def deactivate_task(task_id: int, user: User = Depends(require("checklist.configure")), db: Session = Depends(get_db)):
    task = db.get(ChecklistTask, task_id)
    if not task:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    task.active = False
    audit(db, user, "checklist.task_deactivate", "checklist_task", task.id, {"active": True}, {"active": False})
    db.commit()
    return {"ok": True}


@router.post("/starter", status_code=201)
def starter_templates(body: GenerateIn, user: User = Depends(require("checklist.configure")),
                      db: Session = Depends(get_db)):
    check_location(user, db, body.location_id)
    added = apply_starter(db, body.location_id)
    audit(db, user, "checklist.starter_applied", "location", body.location_id, None, {"tasks_added": added})
    db.commit()
    return {"tasks_added": added}


@router.post("/generate")
def generate_now(body: GenerateIn, user: User = Depends(require("checklist.configure")), db: Session = Depends(get_db)):
    check_location(user, db, body.location_id)
    created = engine.generate_for_location(db, db.get(Location, body.location_id), timeutil.utc_now())
    db.commit()
    return {"created": created}


class DayEndIn(BaseModel):
    apply: bool = False


@router.post("/day-end")
def apply_day_end(body: DayEndIn, user: User = Depends(require("settings.manage")), db: Session = Depends(get_db)):
    """Brings existing tasks with no time and no shift in line with Settings > Working day ends at. Without `apply` it only counts."""
    out = engine.apply_day_end(db, timeutil.utc_now(), body.apply)
    if body.apply:
        audit(db, user, "checklist_day_end_applied", "checklist", None, after=out)
        db.commit()
    return {**out, "applied": body.apply}


def _lead(db: Session) -> int:
    """Minutes before its due time that a task opens for doing; 0 means a task can be done any time on its day."""
    return get_setting(db, "checklist.open_before_minutes")


def _opens_at(inst: ChecklistInstance, task: ChecklistTask, lead: int):
    """Only a task with a set deadline time waits to open; one due at the end of the day or the shift can be done any time before."""
    return inst.due_at - timedelta(minutes=lead) if lead and inst.due_at and task.deadline_time else None


def _serialize(inst: ChecklistInstance, task: ChecklistTask, template: ChecklistTemplate, now, lead: int = 0) -> dict:
    out = row(inst, "id", "task_id", "location_id", "local_date", "shift_key", "status", "due_at",
              "assigned_employee_id", "completed_at", "completed_by", "evidence_path", "reading", "comment",
              "verified_by", "verified_at", "waive_reason", "late_minutes", "late_reason")
    out["effective_status"] = effective_status(inst, now)
    out.update({"description": inst.task_text or task.description, "instructions": inst.task_instructions if inst.task_text else task.instructions, "priority": task.priority,
                "requires_photo": task.requires_photo, "requires_reading": task.requires_reading,
                "requires_verification": task.requires_verification, "category": template.category,
                "frequency": template.frequency, "template_name": template.name,
                "opens_at": (o.isoformat() + "Z") if (o := _opens_at(inst, task, lead)) else None})
    return out


def _base_stmt():
    return (select(ChecklistInstance, ChecklistTask, ChecklistTemplate)
            .join(ChecklistTask, ChecklistTask.id == ChecklistInstance.task_id)
            .join(ChecklistTemplate, ChecklistTemplate.id == ChecklistTask.template_id))


def _steward_filter(user: User):
    emp_id = user.employee.id if user.employee else -1
    return and_(or_(ChecklistInstance.assigned_employee_id == emp_id, ChecklistInstance.assigned_employee_id.is_(None)),
                or_(ChecklistTask.assigned_role.is_(None), ChecklistTask.assigned_role.in_(role_names(user))))


@router.get("/instances")
def list_instances(location_id: int | None = None, day: date | None = None, date_from: date | None = None,
                   date_to: date | None = None, frequency: str | None = None,
                   status_: str | None = Query(None, alias="status"), mine: bool = False, carry_over: bool = False,
                   page: int = 1, size: int = 50,
                   user: User = Depends(require("checklist.view")), db: Session = Depends(get_db)):
    now = timeutil.utc_now()
    stmt = _base_stmt()
    if carry_over:  # tasks of an earlier day that are still open and not yet due, e.g. a night shift's after midnight; `day` is the date they carry over into
        if not day:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Say which day they carry over into")
        stmt = stmt.where(ChecklistInstance.local_date < day, ChecklistInstance.status.in_(OPEN), ChecklistInstance.due_at > now)
        day = None
    allowed = scoped_locations(user, db)
    if location_id is not None:
        check_location(user, db, location_id)
        stmt = stmt.where(ChecklistInstance.location_id == location_id)
    elif allowed is not None:
        stmt = stmt.where(ChecklistInstance.location_id.in_(allowed))
    if day:
        stmt = stmt.where(ChecklistInstance.local_date == day)
    if date_from:
        stmt = stmt.where(ChecklistInstance.local_date >= date_from)
    if date_to:
        stmt = stmt.where(ChecklistInstance.local_date <= date_to)
    if frequency:
        stmt = stmt.where(ChecklistTemplate.frequency == frequency)
    is_late = and_(ChecklistInstance.status.in_(OPEN), ChecklistInstance.due_at < overdue_after(db, now))
    if status_ == "overdue":
        stmt = stmt.where(or_(ChecklistInstance.status == "overdue", is_late))
    elif status_ in OPEN:
        stmt = stmt.where(ChecklistInstance.status == status_, ~is_late)
    elif status_:
        stmt = stmt.where(ChecklistInstance.status == status_)
    if user.role.tier == STEWARD:
        stmt = stmt.where(_steward_filter(user))
    hidden = hidden_templates(db, user)
    if hidden:
        stmt = stmt.where(ChecklistTemplate.id.not_in(hidden))
    if mine and user.employee:
        stmt = stmt.where(ChecklistInstance.assigned_employee_id == user.employee.id)
    stmt = stmt.order_by(ChecklistInstance.local_date.desc(), ChecklistInstance.due_at, ChecklistInstance.id)
    total, rows = paginate(db, stmt, page, size)
    late_now, lead = overdue_after(db, now), _lead(db)
    return {"total": total, "items": [_serialize(i, t, tpl, late_now, lead) for i, t, tpl in rows]}


def _load(db: Session, user: User, instance_id: int):
    found = db.execute(_base_stmt().where(ChecklistInstance.id == instance_id)).first()
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    inst, task, template = found
    check_location(user, db, inst.location_id)
    if not may_see(user, template):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This checklist is not open to your job title")
    if user.role.tier == STEWARD:
        mine = inst.assigned_employee_id in (None, user.employee.id if user.employee else -1)
        if not (mine and (task.assigned_role is None or task.assigned_role in role_names(user))):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This task is assigned to someone else")
    return inst, task, template


@router.get("/instances/{instance_id}")
def get_instance(instance_id: int, user: User = Depends(require("checklist.view")), db: Session = Depends(get_db)):
    inst, task, template = _load(db, user, instance_id)
    return _serialize(inst, task, template, overdue_after(db), _lead(db))


@router.post("/instances/{instance_id}/start")
def start(instance_id: int, user: User = Depends(require("checklist.complete")), db: Session = Depends(get_db)):
    inst, task, template = _load(db, user, instance_id)
    if inst.status not in ("not_started", "failed"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Task is {inst.status}")
    if (o := _opens_at(inst, task, _lead(db))) and timeutil.utc_now() < o:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This task opens at {timeutil.to_local(o, db.get(Location, inst.location_id).timezone):%H:%M}")
    inst.status = "in_progress"
    db.commit()
    return _serialize(inst, task, template, overdue_after(db), _lead(db))


OPEN_STATES = ("not_started", "in_progress", "overdue", "failed")


def announce_if_finished(db: Session, inst: ChecklistInstance, template: ChecklistTemplate, approvers_of: list[int]) -> None:
    """When the last task of one run of a checklist (this checklist, place, day and shift) is ticked, tells people once: the approvers how many tasks wait for them, or,
    when nothing needs approving, the supervisors and managers that it is completed. Ticking the tasks one by one sends nothing."""
    db.flush()
    run = (ChecklistTask.template_id == template.id, ChecklistInstance.location_id == inst.location_id, ChecklistInstance.local_date == inst.local_date, ChecklistInstance.shift_key == inst.shift_key)
    states = list(db.execute(select(ChecklistInstance.status, ChecklistInstance.completed_at).join(ChecklistTask, ChecklistTask.id == ChecklistInstance.task_id).where(*run)).all())
    if not states or any(state in OPEN_STATES for state, _ in states):
        return
    waiting = sum(1 for state, _ in states if state == "pending_verification")
    stamp = max((at for _, at in states if at), default=None)
    where = f"{template.name} - {db.get(Location, inst.location_id).name}"
    key = f"rundone:{template.id}:{inst.location_id}:{inst.local_date:%Y%m%d}:{inst.shift_key}:{stamp:%Y%m%d%H%M%S}" if stamp else f"rundone:{template.id}:{inst.location_id}:{inst.local_date:%Y%m%d}:{inst.shift_key}"
    if waiting:
        notify(db, approvers_of, "verification_needed", f"{where} is complete: {waiting} task{'s' if waiting != 1 else ''} waiting for your approval", key=key,
               location_id=inst.location_id, link="/checklists", priority="high")
    elif get_setting(db, "checklist.notify_completed"):
        notify(db, recipients(db, inst.location_id, SUPERVISOR, MANAGER, category="checklists"), "checklist_completed", f"{where} is completed ({len(states)} tasks)", key=key,
               location_id=inst.location_id, link="/checklists")


def notify_redo(db: Session, inst: ChecklistInstance, task: ChecklistTask, template: ChecklistTemplate, revoked_because: str | None, user_id: int | None = None) -> None:
    """The person who did a task is told to redo it: several tasks of one checklist on one day are one message that lists them."""
    to = user_id or inst.completed_by
    line = task.description + (f" (approval revoked: {revoked_because})" if revoked_because else "")
    notify_grouped(db, [to], "task_rejected", line, group_key=f"redo:{template.id}:{inst.location_id}:{inst.local_date:%Y%m%d}:{inst.shift_key}:{to}",
                   title=lambda n: f"Redo in {template.name}" + (f": {n} tasks" if n > 1 else f": {task.description}"), location_id=inst.location_id, link="/checklists", priority="high")


@router.post("/instances/{instance_id}/complete")
def complete(instance_id: int, body: CompleteIn, user: User = Depends(require("checklist.complete")),
             db: Session = Depends(get_db)):
    inst, task, template = _load(db, user, instance_id)
    if inst.status in ("completed", "pending_verification", "verified", "waived"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Task is already {inst.status}")
    if (o := _opens_at(inst, task, _lead(db))) and timeutil.utc_now() < o:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This task opens at {timeutil.to_local(o, db.get(Location, inst.location_id).timezone):%H:%M}")
    now = timeutil.utc_now()
    location = db.get(Location, inst.location_id)
    require_scan(db, user, "location", location.id, "scan.checklists_required", location.name)
    enforce_work_area(db, body.latitude, body.longitude, body.accuracy, "complete checklist tasks", "checklists")  # not from home
    if inst.local_date > timeutil.local_date(now, location.timezone):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This task is scheduled for a future date")
    if task.requires_reading and body.reading is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A numeric reading is required")
    if task.requires_photo and not is_valid_evidence(body.evidence_path):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Photo evidence is required")
    if body.evidence_path and not is_valid_evidence(body.evidence_path):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown evidence file")
    if inst.status in ("not_started", "in_progress", "overdue") and inst.due_at and now >= inst.due_at + timedelta(minutes=get_setting(db, "checklist.grace_minutes")):
        late = int((now - inst.due_at).total_seconds() // 60)  # a redo after a rejection is not a late start, so only a first completion counts
        reason = (body.late_reason or "").strip()
        if len(reason) < 5:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"This task is overdue by {late} min. Give the reason it is late (at least 5 characters)")
        inst.late_minutes, inst.late_reason = late, reason
    needs_approval = task.requires_verification or get_setting(db, "approval.checklists") == 1
    inst.status = "pending_verification" if needs_approval else "completed"
    inst.completed_at = now
    inst.completed_by = user.id
    inst.task_text, inst.task_instructions = task.description, task.instructions  # the record keeps what the person ticked
    inst.reading, inst.comment, inst.evidence_path = body.reading, body.comment, body.evidence_path
    db.add(TaskCompletion(instance_id=inst.id, user_id=user.id, status=inst.status, comment=body.comment,
                          evidence_path=body.evidence_path))
    who = approvers.active_ids(db, template.approvers) if template.approvers else None
    approvers_of = who or recipients(db, inst.location_id, SUPERVISOR, MANAGER, category="checklists")
    if inst.status == "pending_verification" and task.priority == "critical":  # an urgent task is never hidden in a group
        notify(db, approvers_of, "verification_needed", f"Verify: {task.description}", key=f"verify:{inst.id}", location_id=inst.location_id, link="/checklists", priority="high")
    announce_if_finished(db, inst, template, approvers_of)
    db.commit()
    return _serialize(inst, task, template, overdue_after(db, now), _lead(db))


@router.post("/instances/{instance_id}/verify")
def verify(instance_id: int, body: VerifyIn, user: User = Depends(require("checklist.verify")),
           db: Session = Depends(get_db)):
    inst, task, template = _load(db, user, instance_id)
    if not approvers.may_decide(user, template.approvers):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the people chosen to approve this checklist can decide it")
    if inst.status != "pending_verification":
        raise HTTPException(status.HTTP_409_CONFLICT, "Task is not awaiting verification")
    if inst.completed_by == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot verify your own work")
    if not body.approve and not (body.comment and body.comment.strip()):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A comment is required when rejecting")
    now = timeutil.utc_now()
    inst.status = "verified" if body.approve else "failed"
    inst.verified_by, inst.verified_at = user.id, now
    if body.comment:
        inst.comment = f"{inst.comment}\nVerifier: {body.comment}" if inst.comment else f"Verifier: {body.comment}"
    record_decision(db, user, "checklist_task", inst.id, body.approve, body.comment)
    audit(db, user, "checklist.verify" if body.approve else "checklist.reject", "checklist_instance", inst.id,
          {"status": "pending_verification"}, {"status": inst.status})
    if not body.approve and inst.completed_by:
        notify_redo(db, inst, task, template, None)
    db.commit()
    return _serialize(inst, task, template, overdue_after(db, now), _lead(db))


class VerifyManyIn(BaseModel):
    instance_ids: list[int] = Field(min_length=1, max_length=200)


class ApproveManyIn(VerifyManyIn):
    comment: str | None = Field(default=None, max_length=1000)


@router.post("/instances/verify-many")
def verify_many(body: ApproveManyIn, user: User = Depends(require("checklist.verify")), db: Session = Depends(get_db)):
    """Approves every chosen task that awaits verification; your own work and tasks in other states are skipped."""
    now, approved = timeutil.utc_now(), []
    for inst in db.scalars(select(ChecklistInstance).where(ChecklistInstance.id.in_(set(body.instance_ids)))):
        check_location(user, db, inst.location_id)
        if inst.status != "pending_verification" or inst.completed_by == user.id:
            continue
        template = db.scalar(select(ChecklistTemplate).join(ChecklistTask, ChecklistTask.template_id == ChecklistTemplate.id).where(ChecklistTask.id == inst.task_id))
        if template and not approvers.may_decide(user, template.approvers):
            continue  # someone else is chosen to approve this checklist
        inst.status, inst.verified_by, inst.verified_at = "verified", user.id, now
        if body.comment and body.comment.strip():
            inst.comment = f"{inst.comment}\nVerifier: {body.comment.strip()}" if inst.comment else f"Verifier: {body.comment.strip()}"
        record_decision(db, user, "checklist_task", inst.id, True, body.comment)
        approved.append(inst.id)
    audit(db, user, "checklist.verify_many", "checklist_instance", None, None, {"instance_ids": sorted(approved)})
    db.commit()
    return {"approved": len(approved), "skipped": len(set(body.instance_ids)) - len(approved)}


class RevokeIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


@router.post("/instances/{instance_id}/revoke")
def revoke(instance_id: int, body: RevokeIn, user: User = Depends(require("checklist.revoke")),
           db: Session = Depends(get_db)):
    """Undoes an approved task filled in by mistake: it reopens as not done so staff can redo it. Needs the special revoke authority and a reason."""
    inst, task, template = _load(db, user, instance_id)
    if inst.status != "verified":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an approved task can be revoked")
    now = timeutil.utc_now()
    before = {"status": "verified", "completed_by": inst.completed_by, "completed_at": inst.completed_at.isoformat() if inst.completed_at else None,
              "verified_by": inst.verified_by, "reading": str(inst.reading) if inst.reading is not None else None, "comment": inst.comment,
              "evidence_path": inst.evidence_path}
    redo_by = inst.completed_by
    inst.status = "not_started"
    inst.completed_at = inst.completed_by = inst.verified_by = inst.verified_at = None
    inst.reading = inst.comment = inst.evidence_path = inst.late_minutes = inst.late_reason = None
    db.add(ApprovalRecord(subject_type="checklist_task", subject_id=inst.id, decision="revoked", decided_by=user.id, reason=body.reason))
    audit(db, user, "checklist.revoke", "checklist_instance", inst.id, before, {"status": "not_started", "reason": body.reason})
    if redo_by:
        notify_redo(db, inst, task, template, body.reason, redo_by)
    db.commit()
    return _serialize(inst, task, template, overdue_after(db, now), _lead(db))


class AssignManyIn(VerifyManyIn):
    employee_id: int


class WaiveManyIn(VerifyManyIn):
    reason: str = Field(min_length=5, max_length=500)


def _many(db: Session, user: User, ids: list[int]) -> list[ChecklistInstance]:
    found = list(db.scalars(select(ChecklistInstance).where(ChecklistInstance.id.in_(set(ids)))))
    for inst in found:
        check_location(user, db, inst.location_id)
    return found


@router.post("/instances/assign-many")
def assign_many(body: AssignManyIn, user: User = Depends(require("task.assign")), db: Session = Depends(get_db)):
    """Gives the chosen unfinished tasks to one employee; tasks at a location they do not work at (someone with no outlet works anywhere), or already finished, are skipped."""
    emp = db.get(Employee, body.employee_id)
    if not emp or emp.status != "active":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Employee is not active")
    places = set(db.scalars(select(EmployeeLocation.location_id).where(EmployeeLocation.employee_id == emp.id)))
    now, given = timeutil.utc_now(), []
    for inst in _many(db, user, body.instance_ids):
        if (places and inst.location_id not in places) or inst.status in DONE:  # no outlet set: works anywhere
            continue
        db.add(TaskAssignment(instance_id=inst.id, employee_id=emp.id, assigned_by=user.id))
        inst.assigned_employee_id = emp.id
        given.append(inst.id)
    audit(db, user, "task.assign_many", "checklist_instance", None, None, {"employee_id": emp.id, "instance_ids": sorted(given)})
    if given and emp.user_id:
        notify(db, [emp.user_id], "task_assigned", f"{len(given)} task{'s' if len(given) != 1 else ''} assigned to you",
               key=f"assign-many:{emp.id}:{now.isoformat()}", priority="normal", link="/checklists")
    db.commit()
    return {"assigned": len(given), "skipped": len(set(body.instance_ids)) - len(given)}


@router.post("/instances/waive-many")
def waive_many(body: WaiveManyIn, user: User = Depends(require("checklist.verify")), db: Session = Depends(get_db)):
    """Waives the chosen tasks with one reason; tasks already verified or waived are skipped."""
    now, waived = timeutil.utc_now(), []
    for inst in _many(db, user, body.instance_ids):
        if inst.status in ("verified", "waived"):
            continue
        inst.status, inst.waive_reason, inst.verified_by, inst.verified_at = "waived", body.reason, user.id, now
        waived.append(inst.id)
    audit(db, user, "checklist.waive_many", "checklist_instance", None, None, {"reason": body.reason, "instance_ids": sorted(waived)})
    db.flush()
    close_stale_alerts(db, now)  # their overdue alerts are closed now, not at the next minute
    db.commit()
    return {"waived": len(waived), "skipped": len(set(body.instance_ids)) - len(waived)}


@router.post("/instances/{instance_id}/waive")
def waive(instance_id: int, body: WaiveIn, user: User = Depends(require("checklist.verify")),
          db: Session = Depends(get_db)):
    inst, task, template = _load(db, user, instance_id)
    if inst.status in ("verified", "waived"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Task is already {inst.status}")
    before = inst.status
    inst.status, inst.waive_reason = "waived", body.reason
    inst.verified_by, inst.verified_at = user.id, timeutil.utc_now()
    audit(db, user, "checklist.waive", "checklist_instance", inst.id, {"status": before},
          {"status": "waived", "reason": body.reason})
    db.flush()
    close_stale_alerts(db, inst.verified_at)
    db.commit()
    return _serialize(inst, task, template, overdue_after(db), _lead(db))


@router.post("/instances/{instance_id}/assign")
def assign(instance_id: int, body: AssignIn, user: User = Depends(require("task.assign")),
           db: Session = Depends(get_db)):
    inst, task, template = _load(db, user, instance_id)
    emp = db.get(Employee, body.employee_id)
    places = set(db.scalars(select(EmployeeLocation.location_id).where(EmployeeLocation.employee_id == emp.id))) if emp else set()
    if not emp or (places and inst.location_id not in places) or emp.status != "active":  # no outlet set: works anywhere
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Employee is not active at this location")
    if inst.status in DONE:
        raise HTTPException(status.HTTP_409_CONFLICT, "Task is already finished")
    before = inst.assigned_employee_id
    inst.assigned_employee_id = emp.id
    db.add(TaskAssignment(instance_id=inst.id, employee_id=emp.id, assigned_by=user.id))
    audit(db, user, "task.assign", "checklist_instance", inst.id, {"employee_id": before}, {"employee_id": emp.id})
    if emp.user_id:
        notify(db, [emp.user_id], "task_assigned", f"New task: {task.description}",
               key=f"assign:{inst.id}:{emp.id}", location_id=inst.location_id, due_at=inst.due_at)
    db.commit()
    return _serialize(inst, task, template, overdue_after(db), _lead(db))


DELETE_GRACE_DAYS = 3  # a checklist made in error is noticed within days; older untouched tasks are missed work and stay on record


def _grace_start(db: Session, location_id: int) -> date:
    return timeutil.local_date(timeutil.utc_now(), db.get(Location, location_id).timezone) - timedelta(days=DELETE_GRACE_DAYS)


@router.delete("/templates/{template_id}")
def delete_template(template_id: int, user: User = Depends(require("checklist.configure")), db: Session = Depends(get_db)):
    """Deletes a checklist and its tasks when nothing was ever recorded against them."""
    template = _template_or_404(db, template_id)
    check_location(user, db, template.location_id)
    tasks = list(db.scalars(select(ChecklistTask).where(ChecklistTask.template_id == template.id)))
    if not engine.drop_untouched_instances(db, [t.id for t in tasks], _grace_start(db, template.location_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{template.name} has records of work done; make it inactive instead")
    before = {"name": template.name, "category": template.category, "frequency": template.frequency, "tasks": len(tasks)}
    for task in tasks:
        db.delete(task)
    db.flush()
    db.delete(template)
    audit(db, user, "checklist.template_delete", "checklist_template", template_id, before, None)
    db.commit()
    return {"deleted": template_id}


@router.post("/tasks/{task_id}/remove")
def remove_task(task_id: int, user: User = Depends(require("checklist.configure")), db: Session = Depends(get_db)):
    """Deletes a task nothing was recorded against; one with records should be made inactive instead."""
    task = db.get(ChecklistTask, task_id)
    if not task:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    location_id = _template_or_404(db, task.template_id).location_id
    check_location(user, db, location_id)
    if not engine.drop_untouched_instances(db, [task.id], _grace_start(db, location_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "This task has records of work done; make it inactive instead")
    before = row(task, *TASK_FIELDS)
    db.delete(task)
    audit(db, user, "checklist.task_delete", "checklist_task", task_id, {k: str(v) for k, v in before.items()}, None)
    db.commit()
    return {"deleted": task_id}
