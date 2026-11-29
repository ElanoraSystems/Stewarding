"""Weekly personal hygiene checks: the starter list of things checked and which week a day belongs to."""
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import timeutil
from ..models import Capa, Employee, EmployeeLocation, HygieneAnswer, HygieneCheck, HygieneItem, Location
from ..permissions import MANAGER, SUPERVISOR
from . import capa
from .notify import notify, recipients
from .reference import user_names
from .settings import get_setting

STARTER = [  # (what the checker looks at, a "No" means off food work)
    ("Clean uniform and apron", False), ("Hair covered or tied back", False), ("Hands washed, nails short and clean, no nail polish", True),
    ("No jewellery or watch", False), ("No cuts or sores, or covered with a blue plaster", True), ("No illness symptoms today", True),
    ("Clean closed shoes", False), ("Health card is valid", True),
]


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def items(db: Session, everything: bool = False) -> list[HygieneItem]:
    """The list in order; the starter list is added the first time it is asked for."""
    if db.scalar(select(HygieneItem.id).limit(1)) is None:
        db.add_all(HygieneItem(label=label, critical=critical, position=i) for i, (label, critical) in enumerate(STARTER, 1))
        db.commit()
    query = select(HygieneItem).order_by(HygieneItem.position, HygieneItem.id)
    return list(db.scalars(query if everything else query.where(HygieneItem.active.is_(True))))


def staff_at(db: Session, location_id: int) -> list[Employee]:
    """The active employees tied to an outlet."""
    return list(db.scalars(select(Employee).join(EmployeeLocation, EmployeeLocation.employee_id == Employee.id)
                           .where(EmployeeLocation.location_id == location_id, Employee.status == "active").order_by(Employee.full_name)))


def open_capa(db: Session, emp: Employee, check: HygieneCheck, failed: list[HygieneAnswer], now: datetime) -> Capa:
    """A critical point that failed opens a CAPA; a further critical failure of the same person joins the one that is still open."""
    title = f"{emp.full_name}: personal hygiene check failed"
    what = "; ".join(f"{a.label}: {a.note}" for a in failed)
    live = db.scalar(select(Capa).where(Capa.source == "hygiene", Capa.title == title, Capa.status.in_(capa.LIVE)))
    if live:
        live.occurrences += 1
        live.description = f"{live.description}\n{check.checked_on:%d %b %Y}: {what}"
        return live
    row = Capa(source="hygiene", title=title, severity="high", location_id=check.location_id, raised_by=check.checker_id, raised_at=now,
               due_date=capa.due_in(db, check.location_id, now, 2), description=f"{check.checked_on:%d %b %Y}: {what}")
    db.add(row)
    db.flush()
    notify(db, recipients(db, check.location_id, MANAGER, SUPERVISOR), "capa_opened", f"{capa.number(row)} opened: {title}", key=f"capa:{row.id}",
           body="Decide whether they stay off food work, and write what was done and how it will be prevented.", priority="high", location_id=check.location_id, link=f"/capa?open={row.id}")
    return row


def alerts(db: Session, now: datetime) -> int:
    """Once a week per outlet from the chosen day: who still needs this week's check. The first run of a new week: who missed the last one."""
    made, due_day = 0, get_setting(db, "hygiene.due_weekday")
    for loc in db.scalars(select(Location).where(Location.active.is_(True))):
        today = timeutil.local_date(now, loc.timezone)
        start = week_start(today)
        staff = staff_at(db, loc.id)
        if not staff:
            continue
        for begin, key, title, priority in ((start, "due", "still need this week's hygiene check", "normal"), (start - timedelta(days=7), "missed", "missed last week's hygiene check", "high")):
            if key == "due" and today.weekday() < due_day:
                continue
            if key == "missed" and not db.scalar(select(HygieneCheck.id).where(HygieneCheck.week_start <= begin).limit(1)):
                continue  # nobody has used the checks yet, so the first week is not a miss
            done = set(db.scalars(select(HygieneCheck.employee_id).where(HygieneCheck.week_start == begin)))
            late = [e for e in staff if e.id not in done and (e.date_joined is None or e.date_joined <= begin + timedelta(days=6))]
            if late:
                made += notify(db, recipients(db, loc.id, SUPERVISOR, MANAGER), f"hygiene_{key}", f"{len(late)} at {loc.name} {title}", key=f"hygiene-{key}:{loc.id}:{begin}",
                               body=", ".join(e.full_name for e in late[:8]) + (" and more" if len(late) > 8 else ""), priority=priority, location_id=loc.id, link="/hygiene")
    return made


def groups(db: Session, locations: list[Location], day_from: date, day_to: date) -> list[dict]:
    """The register: every check in the period per outlet, then who was not checked at all in it."""
    who = user_names(db)
    out, places = [], [(loc.id, loc.name) for loc in locations]
    if db.scalar(select(HygieneCheck.id).where(HygieneCheck.location_id.is_(None), HygieneCheck.checked_on >= day_from, HygieneCheck.checked_on <= day_to).limit(1)):
        places.append((None, "Not tied to an outlet"))
    for place, name in places:
        query = select(HygieneCheck).where(HygieneCheck.checked_on >= day_from, HygieneCheck.checked_on <= day_to).order_by(HygieneCheck.checked_on, HygieneCheck.id)
        checks = list(db.scalars(query.where(HygieneCheck.location_id == place) if place else query.where(HygieneCheck.location_id.is_(None))))
        answers: dict[int, list[HygieneAnswer]] = {}
        for a in db.scalars(select(HygieneAnswer).where(HygieneAnswer.check_id.in_([c.id for c in checks]), HygieneAnswer.ok.is_(False))):
            answers.setdefault(a.check_id, []).append(a)
        names = {e.id: e.full_name for e in db.scalars(select(Employee).where(Employee.id.in_({c.employee_id for c in checks})))}
        rows = [{"date": c.checked_on.strftime("%d %b %Y"), "employee": names.get(c.employee_id, ""), "checker": who.get(c.checker_id, ""), "result": "Passed" if c.result == "pass" else "Failed",
                 "failed": "; ".join(f"{a.label}{' (critical)' if a.critical else ''}: {a.note}" for a in answers.get(c.id, [])), "notes": c.notes,
                 "_tone": {} if c.result == "pass" else {"result": "bad"}} for c in checks]
        out.append({"title": f"Hygiene checks: {name}", "meta": [], "columns": [("date", "Date"), ("employee", "Employee"), ("checker", "Checked by"), ("result", "Result"), ("failed", "Points failed"), ("notes", "Notes")],
                    "rows": rows, "totals": [("Checks", len(rows)), ("Passed", sum(r["result"] == "Passed" for r in rows)), ("Failed", sum(r["result"] == "Failed" for r in rows))],
                    "empty": "No hygiene checks in this period."})
        if place:
            seen = {c.employee_id for c in checks}
            missing = [{"employee": e.full_name, "job_title": e.job_title, "_tone": {"employee": "bad"}} for e in staff_at(db, place) if e.id not in seen]
            if missing:
                out.append({"title": f"Not checked in this period: {name}", "meta": [], "columns": [("employee", "Employee"), ("job_title", "Job title")], "rows": missing,
                            "totals": [("Not checked", len(missing))], "empty": ""})
    return out


def check_pdf_doc(db: Session, check: HygieneCheck, emp: Employee, answers: list[HygieneAnswer], checker: str, now: datetime) -> dict:
    """One signed check laid out as a record, with both signatures, for the PDF."""
    from .organization import report_identity, stamp

    day = check.checked_on.strftime("%d %b %Y")
    place = db.get(Location, check.location_id) if check.location_id else None
    identity = report_identity(db)
    rows = [{"point": a.label + (" (critical)" if a.critical else ""), "answer": "Yes" if a.ok else "No", "note": a.note, "_tone": {} if a.ok else {"answer": "bad"}} for a in answers]
    signed = [{"who": f"{emp.full_name} (employee)", "value": check.employee_signature, "when": check.created_at.strftime("%d %b %Y %H:%M UTC")},
              {"who": f"{checker} (checker)", "value": check.checker_signature, "when": check.created_at.strftime("%d %b %Y %H:%M UTC")}]
    return {"kind": "hygiene_check", "title": "Personal Hygiene Check", "period": {"label": day, "from": check.checked_on.isoformat(), "to": check.checked_on.isoformat()},
            "locations": [place.name] if place else [], "prepared_by": checker, "generated_at": stamp(now, identity["timezone"]), "organization": identity,
            "groups": [{"title": f"{emp.full_name}: {'Passed' if check.result == 'pass' else 'Failed'}", "meta": [("Job title", emp.job_title)],
                        "columns": [("point", "Point checked"), ("answer", "Yes / No"), ("note", "What was wrong")], "rows": rows,
                        "totals": [("Points", len(rows)), ("Not met", sum(not a.ok for a in answers))], "empty": ""},
                       {"title": "Signatures", "meta": [], "columns": [("who", "Signed by"), ("value", "Signature"), ("when", "When")], "rows": signed, "totals": [], "empty": ""}]}
