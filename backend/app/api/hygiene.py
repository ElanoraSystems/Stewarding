"""Weekly personal hygiene checks: a checker goes through the list with an employee and both sign."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import current_user, permissions_of, require
from ..models import Employee, EmployeeLocation, HygieneAnswer, HygieneCheck, HygieneItem, User
from ..permissions import MANAGER
from ..services import hygiene as svc
from ..services.exporters import record_to_pdf
from ..services.notify import notify, recipients
from ..services.organization import get_organization
from ..services.reference import user_names
from .compliance import _staff_visible
from .uploads import is_valid_evidence

router = APIRouter(prefix="/api/hygiene", tags=["hygiene"])


class ItemIn(BaseModel):
    label: str = Field(min_length=3, max_length=120)
    critical: bool = False


class ItemPatch(BaseModel):
    label: str | None = Field(default=None, min_length=3, max_length=120)
    critical: bool | None = None
    active: bool | None = None


class AnswerIn(BaseModel):
    item_id: int
    ok: bool
    note: str = Field(default="", max_length=200)


class CheckIn(BaseModel):
    employee_id: int
    answers: list[AnswerIn] = Field(min_length=1, max_length=60)
    notes: str = Field(default="", max_length=300)
    employee_signature: str = Field(min_length=5, max_length=60)
    checker_signature: str = Field(min_length=5, max_length=60)

    @field_validator("notes")
    @classmethod
    def _tidy(cls, v: str) -> str:
        return v.strip()


def _item(i: HygieneItem) -> dict:
    return {"id": i.id, "label": i.label, "critical": i.critical, "active": i.active}


def _answer(a: HygieneAnswer) -> dict:
    return {"label": a.label, "critical": a.critical, "ok": a.ok, "note": a.note}


def _check(c: HygieneCheck, names: dict[int, str], who: dict[int, str], answers: list[HygieneAnswer]) -> dict:
    return {"id": c.id, "employee_id": c.employee_id, "employee": who.get(c.employee_id, ""), "checked_on": c.checked_on.isoformat(), "week_start": c.week_start.isoformat(),
            "result": c.result, "notes": c.notes, "checker": names.get(c.checker_id, ""), "employee_signature": c.employee_signature, "checker_signature": c.checker_signature,
            "answers": [_answer(a) for a in answers]}


def _today(db: Session) -> date:
    return timeutil.local_date(timeutil.utc_now(), get_organization(db)["timezone"])


def _staff(db: Session, user: User) -> list[Employee]:
    """Active employees this checker may check, never the checker themself."""
    visible = _staff_visible(db, user)
    return [e for e in db.scalars(select(Employee).where(Employee.status == "active").order_by(Employee.full_name))
            if e.user_id != user.id and (visible is None or e.id in visible)]


@router.get("/items")
def list_items(user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    return [_item(i) for i in svc.items(db, everything=user.role.tier == MANAGER)]


@router.post("/items", status_code=201)
def add_item(body: ItemIn, user: User = Depends(require("settings.manage")), db: Session = Depends(get_db)):
    last = svc.items(db, everything=True)
    item = HygieneItem(label=body.label.strip(), critical=body.critical, position=(last[-1].position if last else 0) + 1)
    db.add(item)
    db.flush()
    audit(db, user, "hygiene.item_add", "hygiene_item", item.id, None, _item(item))
    db.commit()
    return _item(item)


@router.patch("/items/{item_id}")
def change_item(item_id: int, body: ItemPatch, user: User = Depends(require("settings.manage")), db: Session = Depends(get_db)):
    item = db.get(HygieneItem, item_id)
    if not item:
        raise HTTPException(404, "Not found")
    before = _item(item)
    for key, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(item, key, value.strip() if isinstance(value, str) else value)
    audit(db, user, "hygiene.item_change", "hygiene_item", item.id, before, _item(item))
    db.commit()
    return _item(item)


@router.get("/week")
def this_week(day: date | None = None, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """Who has been checked in the week of `day` (today by default) and who is still to do."""
    start = svc.week_start(day or _today(db))
    staff = _staff(db, user)
    checks = {}
    for c in db.scalars(select(HygieneCheck).where(HygieneCheck.week_start == start, HygieneCheck.employee_id.in_([e.id for e in staff])).order_by(HygieneCheck.id)):
        checks[c.employee_id] = c  # the latest of the week
    rows = [{"employee_id": e.id, "employee": e.full_name, "job_title": e.job_title,
             "status": checks[e.id].result if e.id in checks else "pending", "check_id": checks[e.id].id if e.id in checks else None} for e in staff]
    return {"week_start": start.isoformat(), "rows": rows, "counts": {k: sum(r["status"] == k for r in rows) for k in ("pending", "pass", "fail")}}


@router.post("/checks", status_code=201)
def sign_check(body: CheckIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    emp = next((e for e in _staff(db, user) if e.id == body.employee_id), None)
    if not emp:
        raise HTTPException(404, "That employee is not one you can check")
    live = {i.id: i for i in svc.items(db)}
    given = {a.item_id: a for a in body.answers}
    if len(given) != len(body.answers) or set(given) != set(live):
        raise HTTPException(422, "Answer every item on the list, once")
    if any(not a.ok and len(a.note.strip()) < 3 for a in given.values()):
        raise HTTPException(422, "Say what was wrong for every item marked No")
    if body.employee_signature == body.checker_signature:
        raise HTTPException(422, "The employee and the checker each sign for themselves")
    if not (is_valid_evidence(body.employee_signature) and is_valid_evidence(body.checker_signature)):
        raise HTTPException(422, "A signature is missing or was not saved")
    today = _today(db)
    place = db.scalar(select(EmployeeLocation.location_id).where(EmployeeLocation.employee_id == emp.id).order_by(EmployeeLocation.location_id))
    failed = [a for a in given.values() if not a.ok]
    check = HygieneCheck(employee_id=emp.id, week_start=svc.week_start(today), checked_on=today, location_id=place, checker_id=user.id, result="fail" if failed else "pass",
                         notes=body.notes, employee_signature=body.employee_signature, checker_signature=body.checker_signature)
    db.add(check)
    db.flush()
    answers = [HygieneAnswer(check_id=check.id, item_id=i.id, label=i.label, critical=i.critical, ok=given[i.id].ok, note=given[i.id].note.strip()) for i in live.values()]
    db.add_all(answers)
    if emp.user_id:  # the employee's own copy: they can open it and download the PDF from My hygiene checks
        notify(db, [emp.user_id], "hygiene_signed", f"Your weekly hygiene check was signed: {'passed' if not failed else 'not passed'}", key=f"hygiene-own:{check.id}",
               body=f"Checked by {user_names(db).get(user.id, 'your checker')} on {today:%d %b %Y}.", priority="high" if failed else "normal", location_id=place, link="/my-hygiene")
    if failed:
        critical = any(live[a.item_id].critical for a in failed)
        if critical:
            svc.open_capa(db, emp, check, [a for a in answers if not a.ok and a.critical], timeutil.utc_now())
        notify(db, [u for u in recipients(db, place, MANAGER) if u != user.id], "hygiene_failed", f"{emp.full_name} failed the hygiene check" + (" on a critical point" if critical else ""),
               key=f"hygiene:{check.id}", priority="high" if critical else "normal", location_id=place, link="/hygiene")
    audit(db, user, "hygiene.check", "hygiene_check", check.id, None, {"employee_id": emp.id, "result": check.result})
    db.commit()
    return _check(check, user_names(db), {emp.id: emp.full_name}, answers)


@router.get("/checks")
def history(employee_id: int | None = None, limit: int = 50, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    staff = {e.id: e.full_name for e in _staff(db, user)}
    query = select(HygieneCheck).where(HygieneCheck.employee_id.in_(list(staff))).order_by(HygieneCheck.id.desc()).limit(max(1, min(limit, 200)))
    if employee_id is not None:
        query = query.where(HygieneCheck.employee_id == employee_id)
    checks = list(db.scalars(query))
    answers: dict[int, list[HygieneAnswer]] = {}
    for a in db.scalars(select(HygieneAnswer).where(HygieneAnswer.check_id.in_([c.id for c in checks])).order_by(HygieneAnswer.id)):
        answers.setdefault(a.check_id, []).append(a)
    names = user_names(db)
    return [_check(c, names, staff, answers.get(c.id, [])) for c in checks]


def _answers(db: Session, check_ids: list[int]) -> dict[int, list[HygieneAnswer]]:
    found: dict[int, list[HygieneAnswer]] = {}
    for a in db.scalars(select(HygieneAnswer).where(HygieneAnswer.check_id.in_(check_ids)).order_by(HygieneAnswer.id)):
        found.setdefault(a.check_id, []).append(a)
    return found


@router.get("/mine")
def mine(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The signed checks of the person asking: their own copy, whatever their role."""
    emp = db.scalar(select(Employee).where(Employee.user_id == user.id))
    if not emp:
        return []
    checks = list(db.scalars(select(HygieneCheck).where(HygieneCheck.employee_id == emp.id).order_by(HygieneCheck.id.desc()).limit(104)))
    answers = _answers(db, [c.id for c in checks])
    names = user_names(db)
    return [_check(c, names, {emp.id: emp.full_name}, answers.get(c.id, [])) for c in checks]


@router.get("/checks/{check_id}/pdf")
def check_pdf(check_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The signed check as a PDF, for the employee it is about and for a checker who may see that employee."""
    check = db.get(HygieneCheck, check_id)
    emp = db.get(Employee, check.employee_id) if check else None
    allowed = bool(emp) and (emp.user_id == user.id or ("temp.review" in permissions_of(user) and any(e.id == emp.id for e in _staff(db, user))))
    if not allowed:
        raise HTTPException(404, "Not found")
    answers = db.scalars(select(HygieneAnswer).where(HygieneAnswer.check_id == check.id).order_by(HygieneAnswer.id)).all()
    doc = svc.check_pdf_doc(db, check, emp, list(answers), user_names(db).get(check.checker_id, ""), timeutil.utc_now())
    return Response(record_to_pdf(doc), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="hygiene-check-{emp.employee_code}-{check.checked_on.isoformat()}.pdf"'})
