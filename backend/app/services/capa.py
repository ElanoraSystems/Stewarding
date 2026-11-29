"""The CAPA log: a problem, what was done about it at once, why it happened, what stops it coming back, and a second person's check that it worked.
Failed monitoring readings open one on their own when the point is a critical control point or keeps failing; anything else is raised by hand."""
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import timeutil
from ..models import Capa, Employee, Equipment, Location, Role, RolePermission, TemperatureReading, User
from ..permissions import MANAGER, SUPERVISOR
from . import approvers
from .monitoring import describe
from .notify import notify, recipients
from .reference import user_names

SOURCES = {"monitoring": "Monitoring", "checklist": "Checklist", "complaint": "Customer complaint", "audit": "Inspection or audit", "delivery": "Delivery",
           "pest": "Pest", "hygiene": "Personal hygiene", "recall": "Recall", "other": "Other"}
SEVERITIES = ("low", "medium", "high", "critical")
STATUS_LABEL = {"open": "Open", "in_progress": "In progress", "awaiting_check": "Awaiting check", "closed": "Closed", "void": "Raised in error"}
LIVE = ("open", "in_progress", "awaiting_check")
CHECK_REMINDER = timedelta(hours=24)  # a CAPA left waiting for its check is chased every day
WORK = ("correction", "root_cause", "corrective", "preventive")  # all four are written before a CAPA can go for checking
WORK_LABEL = {"correction": "What was done at once", "root_cause": "Why it happened", "corrective": "Corrective action", "preventive": "Preventive action"}


def number(capa: Capa) -> str:
    return f"CAPA-{capa.id:04d}"


def add_correction(capa: Capa, text: str | None) -> None:
    """What was done at once, taken from the failed reading's corrective action, so it is written once."""
    text = (text or "").strip()
    if text and text not in capa.correction:
        capa.correction = f"{capa.correction}\n{text}".strip()


def open_for_failure(db: Session, eq: Equipment, reading: TemperatureReading, now: datetime, repeated: bool, correction: str = "") -> Capa | None:
    """A failed reading on a critical control point, or on a point that keeps failing, opens a CAPA; a further failure of the same point joins the open one."""
    critical = eq.control_level == "ccp"
    if not (critical or repeated):
        return None
    open_one = db.scalar(select(Capa).where(Capa.equipment_id == eq.id, Capa.source == "monitoring", Capa.status.in_(LIVE)))
    if open_one:
        open_one.occurrences += 1
        open_one.reading_ids = [*(open_one.reading_ids or []), reading.id]
        add_correction(open_one, correction)
        if open_one.status == "awaiting_check":  # it failed again while waiting to be checked, so the fix did not hold
            open_one.status, open_one.verification_note = "in_progress", "Failed again after it was sent for checking"
            log(open_one, None, "Failed again, sent back", "Failed again after it was sent for checking", now)
        return open_one
    capa = Capa(source="monitoring", title=f"{eq.name}: {reading.stage} out of limit", severity="critical" if critical else "high", location_id=eq.location_id,
                equipment_id=eq.id, reading_ids=[reading.id], correction=(correction or "").strip(), raised_at=now, due_date=due_in(db, eq.location_id, now, 2 if critical else 7),
                description=f"{describe(reading)} recorded for {reading.stage} at {eq.name} ({eq.code}); limits {reading.min_limit or '-'} to {reading.max_limit or '-'} {reading.unit or ''}.".replace("  ", " "))
    db.add(capa)
    db.flush()
    notify(db, approvers.audience(db, eq, recipients(db, eq.location_id, MANAGER, SUPERVISOR, category="monitoring")), "capa_opened",
           f"{number(capa)} opened: {capa.title}", key=f"capa:{capa.id}", body="Write what was done, why it happened and how it will be prevented.",
           priority="high", location_id=eq.location_id, link=f"/capa?open={capa.id}")
    return capa


def people(db: Session) -> list[dict]:
    """Who can own a CAPA: active people allowed to review monitoring, which is what the supervisors, head chef and managers hold."""
    names = user_names(db)
    ids = db.scalars(select(User.id).join(Role, User.role_id == Role.id).join(RolePermission, RolePermission.role_id == Role.id)
                     .join(Employee, Employee.user_id == User.id).where(User.active.is_(True), Employee.status == "active", RolePermission.permission == "temp.review"))
    return sorted(({"id": i, "name": names.get(i, "")} for i in set(ids)), key=lambda p: p["name"])


def zones(db: Session) -> dict[int, str]:
    return {loc.id: loc.timezone for loc in db.scalars(select(Location))}


def today_at(zone_of: dict[int, str], location_id: int | None, now: datetime) -> date:
    """The date at the CAPA's outlet, so 'overdue' turns on at the outlet's midnight and not at UTC's."""
    return timeutil.local_date(now, zone_of.get(location_id, "UTC"))


def due_in(db: Session, location_id: int | None, now: datetime, days: int) -> date:
    return today_at(zones(db), location_id, now) + timedelta(days=days)


def log(capa: Capa, user_id: int | None, action: str, note: str | None, now: datetime) -> None:
    """One line of the CAPA's history; the person is none when the system did it."""
    capa.history = [*(capa.history or []), {"at": now.isoformat(), "by": user_id, "action": action, "note": (note or "").strip()}]


def note_rejected(db: Session, reading: TemperatureReading, by: User, now: datetime) -> None:
    """A reading rejected as a recording mistake may have been no real failure: the CAPA it opened records it and the managers are asked whether to take it out."""
    for c in db.scalars(select(Capa).where(Capa.source == "monitoring", Capa.equipment_id == reading.equipment_id, Capa.status.in_(LIVE))):
        if reading.id in (c.reading_ids or []):
            log(c, by.id, "A failed reading behind it was rejected as a recording mistake", reading.reject_reason, now)
            notify(db, recipients(db, c.location_id, MANAGER), "capa_reading_rejected", f"{number(c)}: a failed reading was rejected as a mistake",
                   key=f"capa_rej:{c.id}:{reading.id}", body="If it was not a real failure, mark the CAPA as raised in error.", priority="high", location_id=c.location_id, link=f"/capa?open={c.id}")


def is_overdue(capa: Capa, today: date) -> bool:
    return capa.status in ("open", "in_progress") and capa.due_date is not None and capa.due_date < today


def by_reading(db: Session, readings: list[TemperatureReading]) -> dict[int, dict]:
    """The CAPA each failed reading belongs to, for the monitoring list."""
    points = {r.equipment_id for r in readings}
    found: dict[int, dict] = {}
    for c in db.scalars(select(Capa).where(Capa.source == "monitoring", Capa.equipment_id.in_(points), Capa.status != "void")) if points else []:
        for rid in c.reading_ids or []:
            found[rid] = {"id": c.id, "number": number(c)}
    return found


def add_action(db: Session, reading: TemperatureReading, text: str) -> None:
    """A corrective action written after the failure goes into the CAPA that failure belongs to."""
    for c in db.scalars(select(Capa).where(Capa.source == "monitoring", Capa.equipment_id == reading.equipment_id, Capa.status.in_(("open", "in_progress")))):
        if reading.id in (c.reading_ids or []):
            add_correction(c, text)


def serialize(capa: Capa, names: dict[int, str], places: dict[int, str], today: date, readings: dict[int, TemperatureReading] | None = None) -> dict:
    who = lambda uid: names.get(uid, "") if uid else ""  # noqa: E731
    return {"id": capa.id, "number": number(capa), "source": capa.source, "source_label": SOURCES.get(capa.source, capa.source), "title": capa.title, "description": capa.description,
            "location_id": capa.location_id, "location": places.get(capa.location_id, "") if capa.location_id else "", "equipment_id": capa.equipment_id,
            "readings": [{"id": rid, "at": readings[rid].recorded_at.isoformat(), "stage": readings[rid].stage, "text": describe(readings[rid]), "rejected": readings[rid].rejected_at is not None}
                         for rid in (capa.reading_ids or []) if readings and rid in readings],
            "history": [{"at": h["at"], "by": who(h["by"]) or "System", "action": h["action"], "note": h.get("note", "")} for h in (capa.history or [])],
            "severity": capa.severity, "status": capa.status, "status_label": STATUS_LABEL[capa.status], "overdue": is_overdue(capa, today),
            "correction": capa.correction, "root_cause": capa.root_cause, "corrective": capa.corrective, "preventive": capa.preventive,
            "owner_id": capa.owner_id, "owner": who(capa.owner_id), "due_date": capa.due_date.isoformat() if capa.due_date else None, "occurrences": capa.occurrences,
            "raised_by": who(capa.raised_by) or "System", "raised_at": capa.raised_at.isoformat(), "submitted_by": who(capa.submitted_by),
            "submitted_at": capa.submitted_at.isoformat() if capa.submitted_at else None, "verified_by": who(capa.verified_by),
            "verified_at": capa.verified_at.isoformat() if capa.verified_at else None, "verification_note": capa.verification_note or ""}


def overdue_alerts(db: Session, now: datetime) -> int:
    """One alert when a CAPA passes its due date, to its owner and to the supervisors and managers of the place."""
    created = 0
    zone_of = zones(db)
    for capa in db.scalars(select(Capa).where(Capa.status.in_(("open", "in_progress")), Capa.due_date.is_not(None))):
        if capa.due_date >= today_at(zone_of, capa.location_id, now):
            continue
        who = recipients(db, capa.location_id, SUPERVISOR, MANAGER) + ([capa.owner_id] if capa.owner_id else [])
        created += notify(db, who, "capa_overdue", f"{number(capa)} is overdue: {capa.title}", key=f"capa_late:{capa.id}:{capa.due_date}", priority="high",
                          location_id=capa.location_id, link=f"/capa?open={capa.id}")
    for capa in db.scalars(select(Capa).where(Capa.status == "awaiting_check", Capa.submitted_at < now - CHECK_REMINDER)):
        who = [i for i in recipients(db, capa.location_id, SUPERVISOR, MANAGER) if i not in (capa.owner_id, capa.submitted_by)]
        created += notify(db, who, "capa_check_late", f"{number(capa)} is still waiting to be checked: {capa.title}", key=f"capa_wait:{capa.id}:{now.date()}", priority="high",
                          location_id=capa.location_id, link=f"/capa?open={capa.id}")
    return created


def groups(db: Session, locations: list[Location], day_from: date, day_to: date, status: str | None) -> list[dict]:
    """The CAPA register as a record: one table per location, every CAPA raised in the period."""
    names, out = user_names(db), []
    for loc in locations:
        today = timeutil.local_date(timeutil.utc_now(), loc.timezone)
        rows = []
        for c in db.scalars(select(Capa).where(Capa.location_id == loc.id, Capa.raised_at >= datetime.combine(day_from, datetime.min.time()),
                                               Capa.raised_at < datetime.combine(day_to + timedelta(days=1), datetime.min.time())).order_by(Capa.id)):
            if status and c.status != status:
                continue
            late = is_overdue(c, today)
            rows.append({"number": number(c), "raised": c.raised_at.strftime("%d %b %Y"), "source": SOURCES.get(c.source, c.source), "problem": c.title, "severity": c.severity.capitalize(),
                         "correction": c.correction, "root_cause": c.root_cause, "corrective": c.corrective, "preventive": c.preventive, "owner": names.get(c.owner_id, "") if c.owner_id else "",
                         "due": c.due_date.strftime("%d %b %Y") if c.due_date else "", "status": STATUS_LABEL[c.status] + (" (overdue)" if late else ""),
                         "checked_by": names.get(c.verified_by, "") if c.verified_by else "", "_tone": {"status": "bad" if late else "ok" if c.status == "closed" else "warn"}})
        closed = sum(1 for r in rows if r["status"] == "Closed")
        out.append({"title": f"{loc.name} - CAPA register", "meta": [("Location", loc.name)],
                    "columns": [("number", "CAPA"), ("raised", "Raised"), ("source", "Source"), ("problem", "Problem"), ("severity", "Severity"), ("correction", "Done at once"),
                                ("root_cause", "Cause"), ("corrective", "Corrective action"), ("preventive", "Preventive action"), ("owner", "Owner"), ("due", "Due"),
                                ("status", "Status"), ("checked_by", "Checked by")],
                    "rows": rows, "totals": [("CAPAs", len(rows)), ("Closed", closed), ("Not closed", len(rows) - closed)]})
    return out
