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
           "pest": "Pest", "recall": "Recall", "other": "Other"}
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
        return open_one
    capa = Capa(source="monitoring", title=f"{eq.name}: {reading.stage} out of limit", severity="critical" if critical else "high", location_id=eq.location_id,
                equipment_id=eq.id, reading_ids=[reading.id], correction=(correction or "").strip(), raised_at=now, due_date=(now + timedelta(days=2 if critical else 7)).date(),
                description=f"{describe(reading)} recorded for {reading.stage} at {eq.name} ({eq.code}); limits {reading.min_limit or '-'} to {reading.max_limit or '-'} {reading.unit or ''}.".replace("  ", " "))
    db.add(capa)
    db.flush()
    notify(db, approvers.audience(db, eq, recipients(db, eq.location_id, MANAGER, SUPERVISOR, category="monitoring")), "capa_opened",
           f"{number(capa)} opened: {capa.title}", key=f"capa:{capa.id}", body="Write what was done, why it happened and how it will be prevented.",
           priority="high", location_id=eq.location_id, link="/capa")
    return capa


def people(db: Session) -> list[dict]:
    """Who can own a CAPA: active people allowed to review monitoring, which is what the supervisors, head chef and managers hold."""
    names = user_names(db)
    ids = db.scalars(select(User.id).join(Role, User.role_id == Role.id).join(RolePermission, RolePermission.role_id == Role.id)
                     .join(Employee, Employee.user_id == User.id).where(User.active.is_(True), Employee.status == "active", RolePermission.permission == "temp.review"))
    return sorted(({"id": i, "name": names.get(i, "")} for i in set(ids)), key=lambda p: p["name"])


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
            "readings": [{"id": rid, "at": readings[rid].recorded_at.isoformat(), "stage": readings[rid].stage, "text": describe(readings[rid])} for rid in (capa.reading_ids or []) if readings and rid in readings],
            "severity": capa.severity, "status": capa.status, "status_label": STATUS_LABEL[capa.status], "overdue": is_overdue(capa, today),
            "correction": capa.correction, "root_cause": capa.root_cause, "corrective": capa.corrective, "preventive": capa.preventive,
            "owner_id": capa.owner_id, "owner": who(capa.owner_id), "due_date": capa.due_date.isoformat() if capa.due_date else None, "occurrences": capa.occurrences,
            "raised_by": who(capa.raised_by) or "System", "raised_at": capa.raised_at.isoformat(), "submitted_by": who(capa.submitted_by),
            "submitted_at": capa.submitted_at.isoformat() if capa.submitted_at else None, "verified_by": who(capa.verified_by),
            "verified_at": capa.verified_at.isoformat() if capa.verified_at else None, "verification_note": capa.verification_note or ""}


def overdue_alerts(db: Session, now: datetime) -> int:
    """One alert when a CAPA passes its due date, to its owner and to the supervisors and managers of the place."""
    created = 0
    for capa in db.scalars(select(Capa).where(Capa.status.in_(("open", "in_progress")), Capa.due_date.is_not(None), Capa.due_date < now.date())):
        who = recipients(db, capa.location_id, SUPERVISOR, MANAGER) + ([capa.owner_id] if capa.owner_id else [])
        created += notify(db, who, "capa_overdue", f"{number(capa)} is overdue: {capa.title}", key=f"capa_late:{capa.id}:{capa.due_date}", priority="high",
                          location_id=capa.location_id, link="/capa")
    for capa in db.scalars(select(Capa).where(Capa.status == "awaiting_check", Capa.submitted_at < now - CHECK_REMINDER)):
        who = [i for i in recipients(db, capa.location_id, SUPERVISOR, MANAGER) if i not in (capa.owner_id, capa.submitted_by)]
        created += notify(db, who, "capa_check_late", f"{number(capa)} is still waiting to be checked: {capa.title}", key=f"capa_wait:{capa.id}:{now.date()}", priority="high",
                          location_id=capa.location_id, link="/capa")
    return created


def groups(db: Session, locations: list[Location], day_from: date, day_to: date, status: str | None) -> list[dict]:
    """The CAPA register as a record: one table per location, every CAPA raised in the period."""
    names, today = user_names(db), timeutil.utc_now().date()
    out = []
    for loc in locations:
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
