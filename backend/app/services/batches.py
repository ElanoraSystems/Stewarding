"""In-house batches: a dish cooked in the kitchen has no supplier lot, so its name gets the day it was made and a number.
"Chicken curry" cooled on 10 May 2026 becomes "Chicken curry · 10 May 2026 · #1"; a second one the same day is "#2".
Reheating and defrosting pick the batch from a list, so the same label (and the history that goes with it) follows the food."""
import difflib
import re
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import timeutil
from ..models import Equipment, EquipmentSchedule, Location, ReadingLot, TemperatureReading

SEP = " · "
LABELLED = re.compile(r" · \d{1,2} [A-Za-z]{3} \d{4} · #\d+$")
STORAGE_DAYS = 5  # CXC 39-1993 7.7.4: chilled cooked food is eaten within five days, counting the day it was cooked
BATCH_KIND = "Cooling"  # the monitoring type that starts a batch
COOKING_KIND = "Cooking"  # where a batch is first named, with the day it was cooked
FOLLOW_KINDS = ("Reheating", "Defrosting")  # the logs that continue a batch from storage


def label_for(db: Session, location_id: int, typed: str, now: datetime) -> str:
    """The typed name with the day it was made and the next free number for that name that day; a name that already carries them is kept."""
    name = typed.strip()
    if LABELLED.search(name):
        return name[:120]
    day = timeutil.local_date(now, db.get(Location, location_id).timezone)
    stem = f"{name[:90]}{SEP}{day.day} {day:%b %Y}{SEP}#"
    taken = [r for r in db.scalars(select(TemperatureReading.reference).join(Equipment, Equipment.id == TemperatureReading.equipment_id).where(
        Equipment.location_id == location_id, TemperatureReading.reference.ilike(stem.replace("%", r"\%") + "%", escape="\\"),
        TemperatureReading.rejected_at.is_(None)))]
    numbers = [int(m.group(1)) for r in taken if (m := re.search(r"#(\d+)$", r)) and r.lower().startswith(stem.lower())]
    return f"{stem}{max(numbers, default=0) + 1}"


def in_storage(db: Session, equipment: list[Equipment], days: int = STORAGE_DAYS, now: datetime | None = None) -> list[dict]:
    """The in-house batches cooled at these points in the last `days` days, newest first, with where each has got to."""
    now = now or timeutil.utc_now()
    cooling = {e.id: e for e in equipment if e.kind == BATCH_KIND}
    if not cooling:
        return []
    starts = db.scalars(select(TemperatureReading).join(EquipmentSchedule, EquipmentSchedule.id == TemperatureReading.schedule_id).where(
        TemperatureReading.equipment_id.in_(cooling), EquipmentSchedule.phase == "start", TemperatureReading.reference.is_not(None),
        TemperatureReading.rejected_at.is_(None), TemperatureReading.recorded_at >= now - timedelta(days=days)
    ).order_by(TemperatureReading.recorded_at.desc(), TemperatureReading.id.desc())).all()
    labelled = [s for s in starts if not db.scalar(select(ReadingLot.lot_id).where(ReadingLot.reading_id == s.id).limit(1))]  # a received lot has its own code
    stages: dict[int, int] = {}
    for equipment_id in {s.equipment_id for s in labelled}:
        stages[equipment_id] = db.scalar(select(func.count()).select_from(EquipmentSchedule).where(
            EquipmentSchedule.equipment_id == equipment_id, EquipmentSchedule.active.is_(True), EquipmentSchedule.phase == "finish"))
    out, seen = [], set()
    for s in labelled:
        key = (s.reference or "").lower()
        if key in seen:
            continue
        seen.add(key)
        done = db.scalar(select(func.count(func.distinct(TemperatureReading.schedule_id))).where(
            TemperatureReading.start_reading_id == s.id, TemperatureReading.rejected_at.is_(None)))
        reheated = db.scalar(select(TemperatureReading.id).join(Equipment, Equipment.id == TemperatureReading.equipment_id).join(
            EquipmentSchedule, EquipmentSchedule.id == TemperatureReading.schedule_id).where(
            Equipment.kind == "Reheating", EquipmentSchedule.phase == "start", func.lower(TemperatureReading.reference) == key,
            TemperatureReading.rejected_at.is_(None)).limit(1)) is not None
        out.append({"label": s.reference, "reading_id": s.id, "point": cooling[s.equipment_id].name, "location_id": s.location_id, "cooked_at": s.recorded_at.isoformat() + "Z",
                    "cooled": done >= (stages.get(s.equipment_id) or 0) and done > 0, "reheated": reheated})
    return out


def start_of_batch(db: Session, location_id: int, label: str) -> TemperatureReading | None:
    """The latest cooling time in with this label at the location: the record later steps link to."""
    return db.scalar(select(TemperatureReading).join(Equipment, Equipment.id == TemperatureReading.equipment_id).join(
        EquipmentSchedule, EquipmentSchedule.id == TemperatureReading.schedule_id).where(
        Equipment.kind == BATCH_KIND, EquipmentSchedule.phase == "start", TemperatureReading.location_id == location_id,
        func.lower(TemperatureReading.reference) == label.strip().lower(), TemperatureReading.rejected_at.is_(None)
    ).order_by(TemperatureReading.recorded_at.desc(), TemperatureReading.id.desc()).limit(1))


def trace(db: Session, equipment: list[Equipment], location_id: int, label: str) -> dict:
    """Everything that happened to one batch, oldest first: the cooking, the cooling (time in and time out), each defrost and each reheat. A step is joined by its link when it has one, else by the name."""
    key = label.strip().lower()
    kinds = {e.id: e for e in equipment if e.location_id == location_id}
    if not kinds:
        return {"label": label, "steps": [], "summary": {}}
    rows = db.execute(select(TemperatureReading, EquipmentSchedule).join(EquipmentSchedule, EquipmentSchedule.id == TemperatureReading.schedule_id).where(
        TemperatureReading.equipment_id.in_(kinds), TemperatureReading.rejected_at.is_(None))).all()
    by_id = {r.id: (r, s) for r, s in rows}
    cooling = [r for r, s in rows if kinds[r.equipment_id].kind == BATCH_KIND and s.phase == "start" and (r.reference or "").lower() == key]
    cooling_ids = {r.id for r in cooling}
    cooking_ids = {r.cooked_from_id for r in cooling if r.cooked_from_id}
    picked: dict[int, str] = {}  # reading id -> how it was joined
    for r, s in rows:
        kind = kinds[r.equipment_id].kind
        named = (r.reference or "").lower() == key
        if kind == COOKING_KIND and (r.id in cooking_ids or named):
            picked[r.id] = "link" if r.id in cooking_ids else "name"
        elif kind == BATCH_KIND and s.phase == "start" and r.id in cooling_ids:
            picked[r.id] = "link" if r.cooked_from_id else "name"
        elif kind in FOLLOW_KINDS and s.phase == "start" and (r.cooked_from_id in cooling_ids or named):
            picked[r.id] = "link" if r.cooked_from_id in cooling_ids else "name"
    starts = set(picked)
    for r, s in rows:  # the time outs of the steps above
        if s.phase == "finish" and r.start_reading_id in starts:
            picked[r.id] = picked[r.start_reading_id]
    users = {}
    steps = []
    for rid, how in picked.items():
        r, s = by_id[rid]
        eq = kinds[r.equipment_id]
        steps.append({"id": r.id, "kind": eq.kind, "point": eq.name, "stage": s.stage, "phase": s.phase, "at": r.recorded_at.isoformat() + "Z", "value": float(r.value) if r.value is not None else None,
                      "unit": r.unit, "passed": r.passed, "reference": r.reference, "joined_by": how, "recorded_by": r.recorded_by, "start_id": r.start_reading_id})
    steps.sort(key=lambda x: (x["at"], x["id"]))
    summary = {"cooked": any(x["kind"] == COOKING_KIND for x in steps), "cooled": any(x["kind"] == BATCH_KIND and x["phase"] == "finish" and x["passed"] for x in steps),
               "defrosted": sum(x["kind"] == "Defrosting" and x["phase"] == "start" for x in steps), "reheated": sum(x["kind"] == "Reheating" and x["phase"] == "start" for x in steps),
               "failed": sum(x["passed"] is False for x in steps), "by_name_only": sum(x["joined_by"] == "name" and x["kind"] != COOKING_KIND for x in steps)}
    return {"label": label, "steps": steps, "summary": summary}


def unlinked(db: Session, equipment: list[Equipment], location_id: int, days: int = 30) -> list[dict]:
    """Reheating and Defrosting time ins naming a dish that is joined to no cooled batch, newest first, each with the closest cooled batch it may have meant."""
    kinds = {e.id: e for e in equipment if e.location_id == location_id}
    since = timeutil.utc_now() - timedelta(days=days)
    rows = db.execute(select(TemperatureReading, EquipmentSchedule).join(EquipmentSchedule, EquipmentSchedule.id == TemperatureReading.schedule_id).where(
        TemperatureReading.equipment_id.in_(kinds), TemperatureReading.rejected_at.is_(None), TemperatureReading.recorded_at >= since)).all() if kinds else []
    lots = set(db.scalars(select(ReadingLot.reading_id).where(ReadingLot.reading_id.in_([r.id for r, _ in rows])))) if rows else set()  # a reading with lots is tracked by its lots
    cooled = {(r.reference or "").lower(): r for r, s in rows if kinds[r.equipment_id].kind == BATCH_KIND and s.phase == "start" and r.reference}
    names: dict[str, list[str]] = {}  # the dish name without its day and number, so a typo is matched against the name
    for full in cooled:
        names.setdefault(full.split(" · ")[0], []).append(full)
    out = []
    for r, s in sorted(rows, key=lambda x: (x[0].recorded_at, x[0].id), reverse=True):
        if kinds[r.equipment_id].kind not in FOLLOW_KINDS or s.phase != "start" or r.cooked_from_id or r.id in lots or not (r.reference or "").strip():
            continue
        close = difflib.get_close_matches(r.reference.strip().lower().split(" · ")[0], list(names), n=1, cutoff=0.7)
        close = [max(names[close[0]], key=lambda f: cooled[f].recorded_at)] if close else []  # the latest batch of that dish
        out.append({"id": r.id, "kind": kinds[r.equipment_id].kind, "point": kinds[r.equipment_id].name, "reference": r.reference, "at": r.recorded_at.isoformat() + "Z",
                    "recorded_by": r.recorded_by, "maybe": cooled[close[0]].reference if close else None, "maybe_id": cooled[close[0]].id if close else None})
    return out
