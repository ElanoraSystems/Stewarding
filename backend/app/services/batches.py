"""In-house batches: a dish cooked in the kitchen has no supplier lot, so its name gets the day it was made and a number.
"Chicken curry" cooled on 10 May 2026 becomes "Chicken curry · 10 May 2026 · #1"; a second one the same day is "#2".
Reheating and defrosting pick the batch from a list, so the same label (and the history that goes with it) follows the food."""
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


def label_for(db: Session, location_id: int, typed: str, now: datetime) -> str:
    """The typed name with the day it was made and the next free number for that name that day; a name that already carries them is kept."""
    name = typed.strip()
    if LABELLED.search(name):
        return name[:120]
    day = timeutil.local_date(now, db.get(Location, location_id).timezone)
    stem = f"{name[:90]}{SEP}{day.day} {day:%b %Y}{SEP}#"
    taken = [r for r in db.scalars(select(TemperatureReading.reference).join(Equipment, Equipment.id == TemperatureReading.equipment_id).where(
        Equipment.location_id == location_id, TemperatureReading.reference.like(stem.replace("%", r"\%") + "%", escape="\\"),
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
        out.append({"label": s.reference, "point": cooling[s.equipment_id].name, "location_id": s.location_id, "cooked_at": s.recorded_at.isoformat() + "Z",
                    "cooled": done >= (stages.get(s.equipment_id) or 0) and done > 0, "reheated": reheated})
    return out
