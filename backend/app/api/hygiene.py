"""Weekly personal hygiene checks: a checker goes through the list with an employee. Both draw a signature, or the checker is recorded from their login and the employee acknowledges or disputes."""
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import current_user, permissions_of, require
from ..models import Employee, EmployeeLocation, HygieneAnswer, HygieneCheck, HygieneItem, HygieneWaiver, User
from ..permissions import MANAGER, STEWARD, SUPERVISOR
from ..services import hygiene as svc
from ..services.exporters import record_to_pdf
from ..services.notify import notify, recipients
from ..services.organization import get_organization
from ..services.reference import user_names
from ..services.settings import get_setting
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
    week_start: date | None = None  # a missed earlier week this check is made late for; the current week when left out
    answers: list[AnswerIn] = Field(min_length=1, max_length=60)
    notes: str = Field(default="", max_length=300)
    employee_signature: str = Field(default="", max_length=60)  # drawn signatures, needed only when the check is signed that way
    checker_signature: str = Field(default="", max_length=60)

    @field_validator("notes")
    @classmethod
    def _tidy(cls, v: str) -> str:
        return v.strip()


def _item(i: HygieneItem) -> dict:
    return {"id": i.id, "label": i.label, "critical": i.critical, "active": i.active}


def _answer(a: HygieneAnswer) -> dict:
    return {"label": a.label, "critical": a.critical, "ok": a.ok, "note": a.note}


def _check(c: HygieneCheck, names: dict[int, str], who: dict[int, str], answers: list[HygieneAnswer], ids: dict[int, tuple[str, str]] | None = None) -> dict:
    code, title = (ids or {}).get(c.checker_id, ("", ""))
    return {"id": c.id, "employee_id": c.employee_id, "employee": who.get(c.employee_id, ""), "checked_on": c.checked_on.isoformat(), "week_start": c.week_start.isoformat(),
            "result": c.result, "late": svc.is_late(c), "notes": c.notes, "checker": names.get(c.checker_id, ""), "checker_code": code, "checker_title": title,
            "employee_signature": c.employee_signature, "checker_signature": c.checker_signature, "signoff": c.signoff, "response": c.response,
            "responded_at": c.responded_at.isoformat() if c.responded_at else None, "response_note": c.response_note,
            "resolved_by": names.get(c.resolved_by, "") if c.resolved_by else None, "resolved_at": c.resolved_at.isoformat() if c.resolved_at else None, "resolution_note": c.resolution_note,
            "answers": [_answer(a) for a in answers]}


def _checker_ids(db: Session) -> dict[int, tuple[str, str]]:
    """The employee ID and job title of each person with a login, so a digital record shows who made it."""
    return {e.user_id: (e.employee_code, e.job_title) for e in db.scalars(select(Employee).where(Employee.user_id.is_not(None)))}


def _today(db: Session) -> date:
    return timeutil.local_date(timeutil.utc_now(), get_organization(db)["timezone"])


_TIER_RANK = {STEWARD: 0, SUPERVISOR: 1, MANAGER: 2}


def _staff(db: Session, user: User) -> list[Employee]:
    """Active employees this checker may check: never themself, never someone more senior."""
    visible = _staff_visible(db, user)
    rank = _TIER_RANK[user.role.tier]
    senior = {u.id for u in db.scalars(select(User)) if _TIER_RANK[u.role.tier] > rank}
    return [e for e in db.scalars(select(Employee).where(Employee.status == "active").order_by(Employee.full_name))
            if e.user_id != user.id and e.user_id not in senior and (visible is None or e.id in visible)]


@router.get("/items")
def list_items(user: User = Depends(require("hygiene.check")), db: Session = Depends(get_db)):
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
def this_week(day: date | None = None, user: User = Depends(require("hygiene.check")), db: Session = Depends(get_db)):
    """Any week (this one by default): who was checked, who is still to do or missed it, who is skipped, and how many earlier weeks each person is behind."""
    today = _today(db)
    current = svc.week_start(today)
    start = svc.week_start(day or today)
    mode = "future" if start > current else "past" if start < current else "current"
    end = start + timedelta(days=6)
    staff = [e for e in _staff(db, user) if e.date_joined is None or e.date_joined <= end]  # nobody is listed for a week before they joined
    ids = [e.id for e in staff]
    checks = {}
    for c in db.scalars(select(HygieneCheck).where(HygieneCheck.week_start == start, HygieneCheck.employee_id.in_(ids)).order_by(HygieneCheck.id)):
        checks[c.employee_id] = c  # the latest of the week
    skipped = {e: w for (e, _), w in svc.waivers(db, start, start, ids).items()}
    gaps = svc.behind(db, staff, current)
    who = user_names(db)
    rows = []
    for e in staff:
        c, w = checks.get(e.id), skipped.get(e.id)
        rows.append({"employee_id": e.id, "employee": e.full_name, "job_title": e.job_title,
                     "status": c.result if c else "waived" if w else {"past": "missed", "future": "upcoming"}.get(mode, "pending"), "check_id": c.id if c else None, "late": bool(c and svc.is_late(c)),
                     "waiver_id": w.id if w else None, "waiver_reason": svc.REASONS.get(w.reason, w.reason) if w else None, "waiver_note": w.note if w else None,
                     "waived_by": who.get(w.waived_by, "") if w else None, "has_login": e.user_id is not None, "response": c.response if c else None, "weeks_behind": len(gaps.get(e.id, [])), "behind_weeks": [d.isoformat() for d in gaps.get(e.id, [])]})
    counts = {k: sum(r["status"] == k for r in rows) for k in ("pending", "pass", "fail", "waived", "missed", "upcoming")}
    due_day = get_setting(db, "hygiene.due_weekday")
    return {"week_start": start.isoformat(), "week_end": end.isoformat(), "today": today.isoformat(), "mode": mode, "remind_from": (start + timedelta(days=due_day)).isoformat(),
            "digital": bool(get_setting(db, "hygiene.digital_signoff")), "rows": rows, "counts": {**counts, "behind": sum(r["weeks_behind"] > 0 for r in rows)}, "weeks_back": svc.LOOKBACK_WEEKS, "weeks_ahead": svc.AHEAD_WEEKS}


class WaiverIn(BaseModel):
    employee_id: int
    week_start: date  # any day of the first week to skip; it is moved to that week's Monday
    weeks: int = Field(default=1, ge=1, le=svc.LOOKBACK_WEEKS)  # how many weeks in a row, for a long holiday
    reason: Literal["leave", "sick", "not_working", "other"]
    note: str = Field(default="", max_length=200)

    @field_validator("note")
    @classmethod
    def _tidy(cls, v: str) -> str:
        return v.strip()


@router.post("/waivers", status_code=201)
def skip_weeks(body: WaiverIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """Skip one or more weeks for an employee who is not expected to be checked, with the reason."""
    emp = next((e for e in _staff(db, user) if e.id == body.employee_id), None)
    if not emp:
        raise HTTPException(404, "That employee is not one you can check")
    if body.reason == "other" and len(body.note) < 3:
        raise HTTPException(422, "Say why the week is skipped")
    now_week = svc.week_start(_today(db))
    first = svc.week_start(body.week_start)
    weeks = [first + timedelta(weeks=k) for k in range(body.weeks)]
    if first < now_week - timedelta(weeks=svc.LOOKBACK_WEEKS) or weeks[-1] > now_week + timedelta(weeks=svc.AHEAD_WEEKS):
        raise HTTPException(422, f"Only the last {svc.LOOKBACK_WEEKS} weeks and the next {svc.AHEAD_WEEKS} can be skipped")
    taken = set(db.scalars(select(HygieneCheck.week_start).where(HygieneCheck.employee_id == emp.id, HygieneCheck.week_start.in_(weeks)))) | {w for _, w in svc.waivers(db, weeks[0], weeks[-1], [emp.id])}
    made = [HygieneWaiver(employee_id=emp.id, week_start=w, reason=body.reason, note=body.note, waived_by=user.id) for w in weeks if w not in taken]
    if not made:
        raise HTTPException(409, "Those weeks already have a check or are already skipped")
    db.add_all(made)
    db.flush()
    audit(db, user, "hygiene.skip", "hygiene_waiver", made[0].id, None, {"employee_id": emp.id, "weeks": [w.week_start.isoformat() for w in made], "reason": body.reason, "note": body.note})
    db.commit()
    return {"skipped": [w.week_start.isoformat() for w in made]}


@router.post("/waivers/{waiver_id}/undo")
def undo_skip(waiver_id: int, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    waiver = db.get(HygieneWaiver, waiver_id)
    if not waiver or waiver.voided_at or not any(e.id == waiver.employee_id for e in _staff(db, user)):
        raise HTTPException(404, "Not found")
    waiver.voided_by, waiver.voided_at = user.id, timeutil.utc_now()
    audit(db, user, "hygiene.skip_undo", "hygiene_waiver", waiver.id, None, {"employee_id": waiver.employee_id, "week": waiver.week_start.isoformat()})
    db.commit()
    return {"ok": True}


@router.post("/checks", status_code=201)
def sign_check(body: CheckIn, user: User = Depends(require("hygiene.check")), db: Session = Depends(get_db)):
    emp = next((e for e in _staff(db, user) if e.id == body.employee_id), None)
    if not emp:
        raise HTTPException(404, "That employee is not one you can check")
    live = {i.id: i for i in svc.items(db)}
    given = {a.item_id: a for a in body.answers}
    if len(given) != len(body.answers) or set(given) != set(live):
        raise HTTPException(422, "Answer every item on the list, once")
    if any(not a.ok and len(a.note.strip()) < 3 for a in given.values()):
        raise HTTPException(422, "Say what was wrong for every item marked No")
    digital = bool(get_setting(db, "hygiene.digital_signoff"))
    if not digital:  # both draw a signature on the screen
        if body.employee_signature == body.checker_signature:
            raise HTTPException(422, "The employee and the checker each sign for themselves")
        if not (is_valid_evidence(body.employee_signature) and is_valid_evidence(body.checker_signature)):
            raise HTTPException(422, "A signature is missing or was not saved")
        response, employee_sig, checker_sig = "signed", body.employee_signature, body.checker_signature
    elif emp.user_id is None:  # digital, but they have no login to answer on, so they sign on the screen
        if not is_valid_evidence(body.employee_signature):
            raise HTTPException(422, "This employee has no login to acknowledge on, so they must sign on the screen")
        response, employee_sig, checker_sig = "signed", body.employee_signature, ""
    else:  # digital: the checker is who is logged in, and the employee answers on their own screen
        response, employee_sig, checker_sig = "pending", "", ""
    today = _today(db)
    current = svc.week_start(today)
    for_week = svc.week_start(body.week_start) if body.week_start else current
    if for_week > current or for_week < current - timedelta(weeks=svc.LOOKBACK_WEEKS):
        raise HTTPException(422, f"A check can be made for this week or one of the last {svc.LOOKBACK_WEEKS}")
    if for_week < current:  # a late check fills a gap, so the week must still be empty
        if db.scalar(select(HygieneCheck.id).where(HygieneCheck.employee_id == emp.id, HygieneCheck.week_start == for_week).limit(1)):
            raise HTTPException(409, "That week already has a check")
        if svc.waivers(db, for_week, for_week, [emp.id]):
            raise HTTPException(409, "That week is skipped. Undo the skip first if it should be checked")
    place = db.scalar(select(EmployeeLocation.location_id).where(EmployeeLocation.employee_id == emp.id).order_by(EmployeeLocation.location_id))
    failed = [a for a in given.values() if not a.ok]
    check = HygieneCheck(employee_id=emp.id, week_start=for_week, checked_on=today, location_id=place, checker_id=user.id, result="fail" if failed else "pass",
                         notes=body.notes, employee_signature=employee_sig, checker_signature=checker_sig, signoff="digital" if digital else "signature", response=response)
    db.add(check)
    db.flush()
    answers = [HygieneAnswer(check_id=check.id, item_id=i.id, label=i.label, critical=i.critical, ok=given[i.id].ok, note=given[i.id].note.strip()) for i in live.values()]
    db.add_all(answers)
    if emp.user_id:  # the employee's own copy: they can open it and download the PDF from My hygiene checks
        outcome = "passed" if not failed else "not passed"
        notify(db, [emp.user_id], "hygiene_signed", f"Your weekly hygiene check needs your answer: {outcome}" if response == "pending" else f"Your weekly hygiene check was signed: {outcome}", key=f"hygiene-own:{check.id}",
               body=f"Checked by {user_names(db).get(user.id, 'your checker')} on {today:%d %b %Y}." + (" Open it to acknowledge it or say you do not agree." if response == "pending" else ""),
               priority="high" if failed or response == "pending" else "normal", location_id=place, link="/my-hygiene")
    if failed:
        critical = any(live[a.item_id].critical for a in failed)
        if critical:
            svc.open_capa(db, emp, check, [a for a in answers if not a.ok and a.critical], timeutil.utc_now())
        notify(db, [u for u in recipients(db, place, MANAGER) if u != user.id], "hygiene_failed", f"{emp.full_name} failed the hygiene check" + (" on a critical point" if critical else ""),
               key=f"hygiene:{check.id}", priority="high" if critical else "normal", location_id=place, link="/hygiene")
    audit(db, user, "hygiene.check", "hygiene_check", check.id, None, {"employee_id": emp.id, "result": check.result})
    db.commit()
    return _check(check, user_names(db), {emp.id: emp.full_name}, answers, _checker_ids(db))


@router.get("/checks")
def history(employee_id: int | None = None, limit: int = 50, user: User = Depends(require("hygiene.check")), db: Session = Depends(get_db)):
    staff = {e.id: e.full_name for e in _staff(db, user)}
    query = select(HygieneCheck).where(HygieneCheck.employee_id.in_(list(staff))).order_by(HygieneCheck.id.desc()).limit(max(1, min(limit, 200)))
    if employee_id is not None:
        query = query.where(HygieneCheck.employee_id == employee_id)
    checks = list(db.scalars(query))
    answers: dict[int, list[HygieneAnswer]] = {}
    for a in db.scalars(select(HygieneAnswer).where(HygieneAnswer.check_id.in_([c.id for c in checks])).order_by(HygieneAnswer.id)):
        answers.setdefault(a.check_id, []).append(a)
    names = user_names(db)
    ids = _checker_ids(db)
    return [_check(c, names, staff, answers.get(c.id, []), ids) for c in checks]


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
    ids = _checker_ids(db)
    return [_check(c, names, {emp.id: emp.full_name}, answers.get(c.id, []), ids) for c in checks]


@router.get("/checks/{check_id}/pdf")
def check_pdf(check_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The signed check as a PDF, for the employee it is about and for a checker who may see that employee."""
    check = db.get(HygieneCheck, check_id)
    emp = db.get(Employee, check.employee_id) if check else None
    allowed = bool(emp) and (emp.user_id == user.id or ("hygiene.check" in permissions_of(user) and any(e.id == emp.id for e in _staff(db, user))))
    if not allowed:
        raise HTTPException(404, "Not found")
    answers = db.scalars(select(HygieneAnswer).where(HygieneAnswer.check_id == check.id).order_by(HygieneAnswer.id)).all()
    doc = svc.check_pdf_doc(db, check, emp, list(answers), user_names(db).get(check.checker_id, ""), timeutil.utc_now())
    return Response(record_to_pdf(doc), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="hygiene-check-{emp.employee_code}-{check.checked_on.isoformat()}.pdf"'})


class ResponseIn(BaseModel):
    action: Literal["acknowledge", "dispute"]
    note: str = Field(default="", max_length=300)


@router.post("/checks/{check_id}/respond")
def respond(check_id: int, body: ResponseIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The employee acknowledges their digitally signed-off check, or says they do not agree and why. Only they can, and only once."""
    check = db.get(HygieneCheck, check_id)
    emp = db.get(Employee, check.employee_id) if check else None
    if not emp or emp.user_id != user.id:
        raise HTTPException(404, "Not found")
    if check.response != "pending":
        raise HTTPException(409, "You have already answered this check")
    note = body.note.strip()
    if body.action == "dispute" and len(note) < 5:
        raise HTTPException(422, "Say what you do not agree with")
    check.response, check.responded_at, check.response_note = ("acknowledged" if body.action == "acknowledge" else "disputed"), timeutil.utc_now(), note
    if body.action == "dispute":
        told = {check.checker_id, *recipients(db, check.location_id, MANAGER)} - {user.id}
        notify(db, told, "hygiene_disputed", f"{emp.full_name} does not agree with their hygiene check", key=f"hygiene-dispute:{check.id}", body=note, priority="high", location_id=check.location_id, link="/hygiene?tab=signed")
    audit(db, user, f"hygiene.{body.action}", "hygiene_check", check.id, None, {"note": note})
    db.commit()
    answers = _answers(db, [check.id]).get(check.id, [])
    return _check(check, user_names(db), {emp.id: emp.full_name}, answers, _checker_ids(db))


class ResolveIn(BaseModel):
    note: str = Field(min_length=5, max_length=300)


@router.post("/checks/{check_id}/resolve")
def resolve(check_id: int, body: ResolveIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """A manager closes a dispute with what was decided. If the check was wrong, a new check in the same week replaces it."""
    if user.role.tier != MANAGER:
        raise HTTPException(403, "Only a manager can resolve a dispute")
    check = db.get(HygieneCheck, check_id)
    emp = db.get(Employee, check.employee_id) if check else None
    if not emp or check.response != "disputed" or check.resolved_at:
        raise HTTPException(404, "Not found")
    check.resolved_by, check.resolved_at, check.resolution_note = user.id, timeutil.utc_now(), body.note.strip()
    notify(db, [i for i in {emp.user_id, check.checker_id} if i and i != user.id], "hygiene_resolved", f"The dispute about {emp.full_name}'s hygiene check was resolved", key=f"hygiene-resolved:{check.id}",
           body=check.resolution_note, location_id=check.location_id, link="/my-hygiene")
    audit(db, user, "hygiene.resolve", "hygiene_check", check.id, None, {"note": check.resolution_note})
    db.commit()
    answers = _answers(db, [check.id]).get(check.id, [])
    return _check(check, user_names(db), {emp.id: emp.full_name}, answers, _checker_ids(db))
