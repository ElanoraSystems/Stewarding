from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.orm import Session, aliased

from .. import timeutil
from ..models import (CorrectiveAction, Equipment, EquipmentSchedule, Location, Notification, Shift,
                      TemperatureReading)
from .checklists import is_closed
from .visibility import may_record  # noqa: F401  (the monitoring code imports it from here)
from .reference import locations_by_id, shifts_by_id
from .settings import get_setting

DEFAULT_START = time(6, 0)
CLOSED_ACTIONS = ("resolved", "voided")  # a voided action belonged to a reading that was rejected


def evaluate(value: Decimal, minimum: Decimal | None, maximum: Decimal | None) -> bool:
    return (minimum is None or value >= minimum) and (maximum is None or value <= maximum)


def warns(sched, value: Decimal | None, passed: bool) -> bool:
    """A number that passes but sits in the amber zone: at or past the warning level on either side."""
    if sched.value_type != "number" or value is None or not passed:
        return False
    return (sched.warn_max is not None and value >= sched.warn_max) or (sched.warn_min is not None and value <= sched.warn_min)


LEVEL_LABEL = {"ccp": "CCP", "oprp": "OPRP"}  # a plain PRP carries no label
LEVEL_NAME = {"ccp": "Critical control point (CCP)", "oprp": "Operational PRP (OPRP)"}


def describe(reading) -> str:
    """A reading as people say it: the written or chosen answer, 'Yes' or 'No', or the number with its unit."""
    if reading.value_type in ("text", "choice", "date", "time", "signature", "image"):
        return reading.answer or ""
    if reading.value_type == "yes_no":
        return "Yes" if reading.value == 1 else "No"
    value = f"{reading.value.normalize():f}"
    return f"{value} {reading.unit}".strip() if reading.unit else value


def judge(sched, value, answer, limits: tuple | None = None) -> tuple[Decimal | None, str | None, bool]:
    """Checks an answer against the field's rules and returns the value to store, the answer to store and whether it passed.

    Raises ValueError with a message for the person when the answer is not acceptable.
    """
    if sched.value_type == "number":
        if value is None:
            raise ValueError("Enter a number")
        low, high = limits or (sched.min_value, sched.max_value)  # limits: those of the type of food chosen
        return value, None, evaluate(value, low, high)
    if sched.value_type == "yes_no":
        if value not in (0, 1):
            raise ValueError("Answer yes or no")
        return value, None, value == 1
    text = (answer or "").strip()
    if sched.value_type in ("date", "time"):
        try:
            parsed = date.fromisoformat(text) if sched.value_type == "date" else time.fromisoformat(text)
        except ValueError:
            raise ValueError(f"Enter a valid {sched.value_type}") from None
        return None, parsed.isoformat() if sched.value_type == "date" else parsed.strftime("%H:%M"), True
    if not text:
        raise ValueError("Enter an answer")
    if sched.value_type == "choice":
        if text not in (sched.options or []):
            raise ValueError("Choose one of the listed answers")
        return None, text, text not in (sched.fail_options or [])
    if len(text) > (sched.max_length or 500):
        raise ValueError(f"The answer can be at most {sched.max_length or 500} characters")
    return None, text, True


def food_limits_for(sched, food_type: str | None) -> tuple[Decimal | None, Decimal | None] | None:
    """The limits of the food type chosen on a check that has them; none for a check without. Raises ValueError when no listed type is chosen."""
    if not sched.food_limits:
        return None
    pick = next((f for f in sched.food_limits if f["name"] == food_type), None)
    if pick is None:
        raise ValueError("Choose the type of food")
    to = lambda v: None if v is None else Decimal(str(v))  # noqa: E731
    return to(pick.get("min_value")), to(pick.get("max_value"))


def applies_on(schedule: EquipmentSchedule, day) -> bool:
    """Whether the check is due on this local date, by weekday list and day of month."""
    if schedule.weekdays and str(day.weekday()) not in schedule.weekdays.split(","):
        return False
    return schedule.day_of_month is None or day.day == schedule.day_of_month


def expected_slots(schedule: EquipmentSchedule, shift: Shift | None, tz: str, day) -> list[datetime]:
    """UTC check times for one schedule on a location-local date; none when the check is not due that day."""
    if schedule.timing == "manual" or not applies_on(schedule, day):
        return []
    start = schedule.time_of_day or (shift.start_time if shift else DEFAULT_START)
    first = timeutil.local_to_utc(day, start, tz)
    if schedule.timing != "interval" or not schedule.interval_minutes:
        return [first]
    end = (timeutil.shift_end_utc(day, shift.start_time, shift.end_time, tz) if shift
           else timeutil.local_to_utc(day + timedelta(days=1), time(0, 0), tz))
    slots, current = [], first
    while current < end:
        slots.append(current)
        current += timedelta(minutes=schedule.interval_minutes)
    return slots


def has_reading(sorted_times: list[datetime], low: datetime, high: datetime) -> bool:
    """Whether any time lies in [low, high); a binary search over a sorted list, so O(log n) rather than a scan."""
    i = bisect_left(sorted_times, low)
    return i < len(sorted_times) and sorted_times[i] < high


def window_low(slot: datetime, first: bool, day_start: datetime, grace: timedelta) -> datetime:
    """Where a slot's window opens; the first slot of the day also accepts a reading from earlier that day."""
    return min(day_start, slot - grace) if first else slot - grace


def slot_status(slot: datetime, upper: datetime, readings: list[datetime], now: datetime, grace: int, low: datetime | None = None) -> str:
    """`readings` must be sorted; `low` is where the slot's window opens, a grace period before the slot when not given."""
    window_start = low or slot - timedelta(minutes=grace)
    if has_reading(readings, window_start, upper):
        return "done"
    if now < slot:
        return "upcoming"
    return "due" if now <= slot + timedelta(minutes=grace) else "overdue"


def due_checks(db: Session, equipment: list[Equipment], now: datetime) -> list[dict]:
    """Every expected check today for the given equipment, with done/due/overdue/upcoming status.

    Schedules and readings of all the points come from two queries and are grouped in dictionaries, instead of
    two queries per point and per schedule.
    """
    grace = get_setting(db, "temp.due_grace_minutes")
    shifts, locations = shifts_by_id(db), locations_by_id(db)
    active = [eq for eq in equipment if eq.active]
    if not active:
        return []
    schedules: dict[int, list[EquipmentSchedule]] = defaultdict(list)
    for sched in db.scalars(select(EquipmentSchedule).where(EquipmentSchedule.equipment_id.in_([eq.id for eq in active]),
                                                            EquipmentSchedule.active.is_(True),
                                                            EquipmentSchedule.phase.is_distinct_from("finish"),
                                                            EquipmentSchedule.required.is_(True)).order_by(EquipmentSchedule.id)):
        schedules[sched.equipment_id].append(sched)
    starts = {}
    for eq in active:
        tz = locations[eq.location_id].timezone
        starts[eq.id] = timeutil.local_to_utc(timeutil.local_date(now, tz), time(0, 0), tz) - timedelta(minutes=grace)
    times: dict[int, list[datetime]] = defaultdict(list)
    ids = [s.id for scheds in schedules.values() for s in scheds]
    if ids:
        for schedule_id, recorded_at in db.execute(select(TemperatureReading.schedule_id, TemperatureReading.recorded_at).where(
                TemperatureReading.schedule_id.in_(ids), TemperatureReading.retest_of_id.is_(None), TemperatureReading.rejected_at.is_(None),
                TemperatureReading.recorded_at >= min(starts.values()))):
            times[schedule_id].append(recorded_at)
    out = []
    for eq in active:
        tz = locations[eq.location_id].timezone
        day = timeutil.local_date(now, tz)
        if is_closed(db, eq.location_id, day):
            continue  # a closed day expects no checks
        day_start = timeutil.local_to_utc(day, time(0, 0), tz)
        end_of_day = timeutil.local_to_utc(day + timedelta(days=1), time(0, 0), tz)
        for sched in schedules[eq.id]:
            slots = expected_slots(sched, shifts.get(sched.shift_id), tz, day)
            mine = sorted(t for t in times[sched.id] if t >= starts[eq.id])
            for i, slot in enumerate(slots):
                upper = slots[i + 1] if i + 1 < len(slots) else end_of_day
                out.append({"equipment_id": eq.id, "equipment": eq.name, "location_id": eq.location_id,
                            "schedule_id": sched.id, "stage": sched.stage,
                            "slot_at": slot.isoformat() + "Z", "opens_at": (slot - timedelta(minutes=grace)).isoformat() + "Z", "open": slot - timedelta(minutes=grace) <= now,
                            "status": slot_status(slot, upper, mine, now, grace, window_low(slot, i == 0, day_start, timedelta(minutes=grace)))})
    return out


def late_minutes_for(db: Session, eq: Equipment, sched: EquipmentSchedule, now: datetime) -> int | None:
    """How long after its time and the grace period a scheduled check is being recorded; none when it is on time, on demand, or a time in or out."""
    if sched.timing == "manual" or sched.phase in ("start", "finish"):
        return None
    grace = get_setting(db, "temp.due_grace_minutes")
    location = db.get(Location, eq.location_id)
    tz, day = location.timezone, timeutil.local_date(now, location.timezone)
    started = [s for s in expected_slots(sched, db.get(Shift, sched.shift_id) if sched.shift_id else None, tz, day) if s - timedelta(minutes=grace) <= now]
    late = (now - started[-1]).total_seconds() / 60 - grace if started else 0
    return int(late) if late >= 1 else None


def already_recorded(db: Session, eq: Equipment, sched: EquipmentSchedule, now: datetime) -> bool:
    """Whether the check's current scheduled time already has a reading; on-demand checks and both halves of a time in / time out log never do:
    every item defrosted or cooled is its own entry, however many there are in a day."""
    if sched.timing == "manual" or sched.phase in ("start", "finish"):
        return False
    grace = get_setting(db, "temp.due_grace_minutes")
    location = db.get(Location, eq.location_id)
    tz, day = location.timezone, timeutil.local_date(now, location.timezone)
    slots = expected_slots(sched, db.get(Shift, sched.shift_id) if sched.shift_id else None, tz, day)
    started = [i for i, slot in enumerate(slots) if slot - timedelta(minutes=grace) <= now]
    if not started:
        return False
    i = started[-1]
    upper = slots[i + 1] if i + 1 < len(slots) else timeutil.local_to_utc(day + timedelta(days=1), time(0, 0), tz)
    low = window_low(slots[i], i == 0, timeutil.local_to_utc(day, time(0, 0), tz), timedelta(minutes=grace))
    times = sorted(db.scalars(select(TemperatureReading.recorded_at).where(
        TemperatureReading.schedule_id == sched.id, TemperatureReading.retest_of_id.is_(None), TemperatureReading.rejected_at.is_(None),
        TemperatureReading.recorded_at >= low, TemperatureReading.recorded_at < upper)))
    return has_reading(times, low, upper)


def closed_until(db: Session, eq: Equipment, sched: EquipmentSchedule, now: datetime) -> datetime | None:
    """When a scheduled check opens for recording, or none if it is open now, has no set time today or is a time in or out log."""
    if sched.timing == "manual" or sched.phase:
        return None
    location = db.get(Location, eq.location_id)
    day = timeutil.local_date(now, location.timezone)
    slots = expected_slots(sched, db.get(Shift, sched.shift_id) if sched.shift_id else None, location.timezone, day)
    opens = timedelta(minutes=get_setting(db, "temp.due_grace_minutes"))
    if not slots or any(slot - opens <= now for slot in slots):
        return None
    return slots[0] - opens


def missed_checks(db: Session, eq: Equipment, d_from, d_to, now: datetime) -> list[tuple[datetime, EquipmentSchedule]] | None:
    """Scheduled checks of a point that were due in the period and have no reading, with their due times; none (not an empty list) when the point has no timed checks
    or nothing has ever been recorded on it, since before its first reading nobody can say it was meant to be checked. A closed day expects nothing."""
    scheds = list(db.scalars(select(EquipmentSchedule).where(EquipmentSchedule.equipment_id == eq.id, EquipmentSchedule.active.is_(True), EquipmentSchedule.required.is_(True),
                                                             EquipmentSchedule.timing != "manual", EquipmentSchedule.phase.is_distinct_from("finish"))))
    first = db.scalar(select(func.min(TemperatureReading.recorded_at)).where(TemperatureReading.equipment_id == eq.id, TemperatureReading.rejected_at.is_(None)))
    if not scheds or first is None or not eq.active:
        return None
    tz = db.get(Location, eq.location_id).timezone
    grace = timedelta(minutes=get_setting(db, "temp.due_grace_minutes"))
    shifts = shifts_by_id(db)
    since = timeutil.local_to_utc(d_from, time(0, 0), tz) - grace
    times: dict[int, list[datetime]] = {sid: [] for sid in (x.id for x in scheds)}
    for sid, at in db.execute(select(TemperatureReading.schedule_id, TemperatureReading.recorded_at).where(
            TemperatureReading.equipment_id == eq.id, TemperatureReading.retest_of_id.is_(None), TemperatureReading.rejected_at.is_(None),
            TemperatureReading.recorded_at >= since, TemperatureReading.recorded_at < timeutil.local_to_utc(d_to + timedelta(days=1), time(0, 0), tz))):
        if sid in times:
            times[sid].append(at)
    for found in times.values():
        found.sort()
    first_day = timeutil.local_date(first, tz)
    missed: list[tuple[datetime, EquipmentSchedule]] = []
    day = max(d_from, first_day)
    while day <= d_to:
        if not is_closed(db, eq.location_id, day):
            day_start, day_end = timeutil.local_to_utc(day, time(0, 0), tz), timeutil.local_to_utc(day + timedelta(days=1), time(0, 0), tz)
            for sched in scheds:
                slots = expected_slots(sched, shifts.get(sched.shift_id), tz, day)
                for i, slot in enumerate(slots):
                    if now <= slot + grace:
                        continue
                    upper = slots[i + 1] if i + 1 < len(slots) else day_end
                    if not has_reading(times[sched.id], window_low(slot, i == 0, day_start, grace), upper):
                        missed.append((slot, sched))
        day += timedelta(days=1)
    return sorted(missed, key=lambda m: (m[0], m[1].id))


DATED_KINDS = ("Defrosting", "Cooling", "Reheating")  # entries that may be given the time they were really done
UNTIMED_KINDS = ("Defrosting", "Cooling")  # monitoring types with no running clock or missed-time alert; the order of the cooling stages still holds


def pending_entries(db: Session, equipment: list[Equipment], now: datetime) -> list[dict]:
    """Time-in entries of two-step logs that still wait for their time out, oldest first."""
    points = {eq.id: eq for eq in equipment if eq.active}
    if not points:
        return []
    lead: dict[int, set[int]] = {}  # a point can have a time in at several times a day
    finish: dict[int, list[tuple[int, int | None]]] = defaultdict(list)  # a time out's checks, with the minutes after the time in each is due
    for equipment_id, schedule_id, phase, due_in in db.execute(select(EquipmentSchedule.equipment_id, EquipmentSchedule.id, EquipmentSchedule.phase, EquipmentSchedule.max_open_minutes).where(
            EquipmentSchedule.equipment_id.in_(points), EquipmentSchedule.active.is_(True), EquipmentSchedule.phase.is_not(None)).order_by(EquipmentSchedule.id)):
        if phase == "start":
            lead.setdefault(equipment_id, set()).add(schedule_id)
        else:
            finish[equipment_id].append((schedule_id, due_in))
    lead_ids = [schedule_id for equipment_id, ids in lead.items() if equipment_id in finish for schedule_id in ids]
    if not lead_ids:
        return []
    # a cooling log has stages, each with its own deadline: the entry closes with the last stage (the longest deadline); other logs close with any time out
    closing: set[int] = set()
    stages: dict[int, list[tuple[int, int]]] = {}
    for equipment_id, checks in finish.items():
        timed = sorted((due_in, schedule_id) for schedule_id, due_in in checks if due_in)
        stages[equipment_id] = [(schedule_id, due_in) for due_in, schedule_id in timed]
        last = timed[-1][0] if timed else None
        closing |= {schedule_id for schedule_id, due_in in checks if not timed or due_in == last}
    closed = select(TemperatureReading.start_reading_id).where(TemperatureReading.start_reading_id.is_not(None), TemperatureReading.schedule_id.in_(closing))
    entries = db.scalars(select(TemperatureReading).where(
        TemperatureReading.schedule_id.in_(lead_ids), TemperatureReading.retest_of_id.is_(None), TemperatureReading.rejected_at.is_(None),
        TemperatureReading.id.not_in(closed)).order_by(TemperatureReading.recorded_at).limit(200))
    entries = list(entries)
    own = dict(db.execute(select(EquipmentSchedule.id, EquipmentSchedule.max_open_minutes).where(EquipmentSchedule.id.in_({r.schedule_id for r in entries} or {0}))).all())
    recorded: dict[int, set[int]] = defaultdict(set)
    for start_id, schedule_id in db.execute(select(TemperatureReading.start_reading_id, TemperatureReading.schedule_id).where(
            TemperatureReading.start_reading_id.in_([r.id for r in entries] or [0]), TemperatureReading.rejected_at.is_(None))):
        recorded[start_id].add(schedule_id)
    global_hours = get_setting(db, "temp.pending_alert_hours")
    out = []
    for r in entries:
        open_minutes = int((now - r.recorded_at).total_seconds() // 60)
        next_stage = next(((sid, due_in) for sid, due_in in stages.get(r.equipment_id, []) if sid not in recorded[r.id]), None)
        limit = (next_stage[1] if next_stage else None) or r.expected_minutes or own.get(r.schedule_id) or (global_hours * 60 if global_hours else None)  # the stage's own deadline, else this item's own time, else the check's, else the general setting
        if points[r.equipment_id].kind in UNTIMED_KINDS:
            limit = None  # these are written up after the work, so a clock on them would only raise false alarms
        next_check = next_stage[0] if next_stage else finish[r.equipment_id][0][0]
        out.append({"start_reading_id": r.id, "equipment_id": r.equipment_id, "equipment": points[r.equipment_id].name,
                    "location_id": r.location_id, "item": r.reference, "started_at": r.recorded_at.isoformat() + "Z", "started_by": r.recorded_by,
                    "minutes_open": open_minutes, "limit_minutes": limit, "minutes_left": limit - open_minutes if limit else None,
                    "next_schedule_id": next_check, "stage": db.scalar(select(EquipmentSchedule.stage).where(EquipmentSchedule.id == next_check)) if next_stage else None})
    return out


def resolve_alerts(db: Session, reading_id: int, now: datetime) -> None:
    db.execute(update(Notification).where(Notification.dedupe_key == f"temp_fail:{reading_id}",
                                          Notification.resolved_at.is_(None)).values(resolved_at=now))


def resolve_chain(db: Session, reading: TemperatureReading, now: datetime) -> None:
    """A passing retest closes the open corrective action on every earlier reading in its chain."""
    previous_id = reading.retest_of_id
    while previous_id:
        for action in db.scalars(select(CorrectiveAction).where(CorrectiveAction.reading_id == previous_id,
                                                                CorrectiveAction.status.not_in(CLOSED_ACTIONS))):
            action.status, action.resolved_at = "resolved", now
        resolve_alerts(db, previous_id, now)
        previous_id = db.scalar(select(TemperatureReading.retest_of_id).where(TemperatureReading.id == previous_id))


def failure_counts(db: Session, equipment_ids: list[int], now: datetime) -> dict[int, int]:
    """Recent failed readings per point from one grouped query, for the points that have any."""
    if not equipment_ids:
        return {}
    since = now - timedelta(days=get_setting(db, "temp.repeat_failure_days"))
    return dict(db.execute(select(TemperatureReading.equipment_id, func.count()).where(
        TemperatureReading.equipment_id.in_(equipment_ids), TemperatureReading.passed.is_(False), TemperatureReading.rejected_at.is_(None),
        TemperatureReading.recorded_at >= since).group_by(TemperatureReading.equipment_id)).all())


def failure_count(db: Session, equipment_id: int, now: datetime) -> int:
    since = now - timedelta(days=get_setting(db, "temp.repeat_failure_days"))
    return db.scalar(select(func.count()).select_from(TemperatureReading).where(
        TemperatureReading.equipment_id == equipment_id, TemperatureReading.passed.is_(False), TemperatureReading.rejected_at.is_(None),
        TemperatureReading.recorded_at >= since))


def ready_for_approval():
    """SQL for readings that may go for approval. A time in of a two-step log (defrosting, cooling, reheating) waits until its time out is recorded: both times are approved together, never one alone."""
    finish = aliased(TemperatureReading)
    is_time_in = TemperatureReading.schedule_id.in_(select(EquipmentSchedule.id).where(EquipmentSchedule.phase == "start"))
    closed = exists().where(finish.start_reading_id == TemperatureReading.id, finish.rejected_at.is_(None))
    return or_(~is_time_in, closed)


def waiting_for_time_out(db: Session, reading: TemperatureReading) -> bool:
    """True for a time in whose time out has not been recorded yet: it is not yet up for approval."""
    if reading.rejected_at or not reading.schedule_id:
        return False
    if db.scalar(select(EquipmentSchedule.phase).where(EquipmentSchedule.id == reading.schedule_id)) != "start":
        return False
    return not db.scalar(select(TemperatureReading.id).where(TemperatureReading.start_reading_id == reading.id, TemperatureReading.rejected_at.is_(None)))
