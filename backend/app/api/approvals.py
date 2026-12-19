"""Everything waiting for an approver in one list: checklist tasks done and monitoring readings recorded."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user, permissions_of, require, scoped_locations
from ..models import ChecklistInstance, ChecklistTask, ChecklistTemplate, Equipment, TemperatureReading, User
from .. import timeutil
from ..services import approvers, rush
from ..services.monitoring import describe, ready_for_approval
from ..services.reference import user_names
from ..services.visibility import hidden_points, hidden_templates

router = APIRouter(prefix="/api/approvals", tags=["approvals"])
LIMIT = 200


@router.get("/approvers")
def who_can_approve(kind: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The people who can be chosen to approve a kind of work: checklists or monitoring."""
    if kind not in ("checklists", "monitoring"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose checklists or monitoring")
    return approvers.candidates(db, approvers.CHECKLISTS if kind == "checklists" else approvers.MONITORING)


@router.get("")
def waiting_for_approval(tasks_limit: int = Query(LIMIT, ge=1, le=5000), readings_limit: int = Query(LIMIT, ge=1, le=5000),
                         user: User = Depends(current_user), db: Session = Depends(get_db)):
    """What this person may approve and has not yet: tasks (checklist approval) and readings (monitoring review), oldest first, never their own work.
    Each list returns its first `*_limit` entries; the totals say how many wait in all, so the page can offer to load more."""
    perms, allowed, names = permissions_of(user), scoped_locations(user, db), user_names(db)
    tasks, readings, tasks_total, readings_total = [], [], 0, 0
    if "checklist.verify" in perms:
        stmt = (select(ChecklistInstance, ChecklistTask, ChecklistTemplate)
                .join(ChecklistTask, ChecklistTask.id == ChecklistInstance.task_id)
                .join(ChecklistTemplate, ChecklistTemplate.id == ChecklistTask.template_id)
                .where(ChecklistInstance.status == "pending_verification", ChecklistInstance.completed_by != user.id))
        if allowed is not None:
            stmt = stmt.where(ChecklistInstance.location_id.in_(allowed))
        if hidden := hidden_templates(db, user):
            stmt = stmt.where(ChecklistTemplate.id.not_in(hidden))
        found = [row for row in db.execute(stmt.order_by(ChecklistInstance.completed_at, ChecklistInstance.id)).all()
                 if approvers.may_decide(user, row[2].approvers)]  # someone else may be chosen to approve a checklist
        tasks_total = len(found)
        shown = found[:tasks_limit]
        burst = rush.bursts(db, [row[0] for row in shown])
        for inst, task, template in shown:
            tasks.append({"id": inst.id, "description": inst.task_text or task.description, "checklist": template.name, "location_id": inst.location_id,
                          "local_date": inst.local_date.isoformat(), "done_by": names.get(inst.completed_by, ""), "done_at": inst.completed_at.isoformat() + "Z",
                          "comment": inst.comment, "has_photo": bool(inst.evidence_path), "late_minutes": inst.late_minutes, "late_reason": inst.late_reason, "burst": burst.get(inst.id)})
    if "temp.review" in perms:
        stmt = (select(TemperatureReading, Equipment).join(Equipment, Equipment.id == TemperatureReading.equipment_id)
                .where(TemperatureReading.reviewed_at.is_(None), TemperatureReading.rejected_at.is_(None), TemperatureReading.recorded_by != user.id, ready_for_approval()))
        if allowed is not None:
            stmt = stmt.where(TemperatureReading.location_id.in_(allowed))
        if hidden := hidden_points(db, user):
            stmt = stmt.where(TemperatureReading.equipment_id.not_in(hidden))
        found = [row for row in db.execute(stmt.order_by(TemperatureReading.recorded_at, TemperatureReading.id)).all()
                 if approvers.may_decide(user, row[1].approvers)]  # someone else may be chosen to review a log
        readings_total = len(found)
        for reading, eq in found[:readings_limit]:
            readings.append({"id": reading.id, "equipment": eq.name, "stage": reading.stage, "value": describe(reading), "passed": reading.passed,
                             "location_id": reading.location_id, "done_by": names.get(reading.recorded_by, ""), "done_at": reading.recorded_at.isoformat() + "Z",
                             "comment": reading.comment, "control": eq.control_level, "late_minutes": reading.late_minutes})
    return {"tasks": tasks, "readings": readings, "tasks_total": tasks_total, "readings_total": readings_total, "count": tasks_total + readings_total}


@router.get("/approved")
def recently_approved(days: int = Query(7, ge=1, le=60), user: User = Depends(require("checklist.verify")), db: Session = Depends(get_db)):
    """Checklist tasks approved in the last few days, newest first, so a mistaken approval can be found and revoked."""
    allowed, names = scoped_locations(user, db), user_names(db)
    since = timeutil.utc_now() - timedelta(days=days)
    stmt = (select(ChecklistInstance, ChecklistTask, ChecklistTemplate)
            .join(ChecklistTask, ChecklistTask.id == ChecklistInstance.task_id)
            .join(ChecklistTemplate, ChecklistTemplate.id == ChecklistTask.template_id)
            .where(ChecklistInstance.status == "verified", ChecklistInstance.verified_at >= since))
    if allowed is not None:
        stmt = stmt.where(ChecklistInstance.location_id.in_(allowed))
    if hidden := hidden_templates(db, user):
        stmt = stmt.where(ChecklistTemplate.id.not_in(hidden))
    rows = db.execute(stmt.order_by(ChecklistInstance.verified_at.desc(), ChecklistInstance.id.desc()).limit(LIMIT)).all()
    return {"tasks": [{"id": i.id, "description": i.task_text or t.description, "checklist": tpl.name, "location_id": i.location_id,
                       "local_date": i.local_date.isoformat(), "done_by": names.get(i.completed_by, ""), "approved_by": names.get(i.verified_by, ""),
                       "approved_at": i.verified_at.isoformat() + "Z"} for i, t, tpl in rows], "days": days}
