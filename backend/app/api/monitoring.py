from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..pagination import iso
from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import check_location, require, scoped_locations
from ..models import (ApprovalRecord, CorrectiveAction, Employee, Equipment, EquipmentSchedule, FoodItem, Location, Lot, Notification, Probe, ReadingLot,
                      TemperatureReading, User)
from ..pagination import paginate, row
from ..permissions import MANAGER, SUPERVISOR
from ..services import approvers, batches, calibration, capa
from ..services.notify import notify, recipients
from ..services.scan import require_scan
from ..services.settings import get_setting
from ..services.traceability import usable
from ..services.approvals import record_decision
from ..services.work_area import enforce_work_area
from ..services.visibility import hidden_points
from ..services.monitoring import (waiting_for_time_out, CLOSED_ACTIONS, LEVEL_LABEL, warns, may_record, already_recorded, late_minutes_for, closed_until, describe, due_checks, failure_count, food_limits_for, judge, pending_entries,
                                  resolve_alerts, resolve_chain, UNTIMED_KINDS, DATED_KINDS)
from .equipment import serialize as serialize_equipment
from .uploads import is_valid_evidence

FROM_LOT: ContextVar[bool] = ContextVar("from_lot", default=False)  # the entry is being made by a lot's own defrost, which has already thawed the lot


router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])

READING_FIELDS = ("id", "equipment_id", "schedule_id", "location_id", "recorded_at", "stage", "source", "parameter", "unit",
                  "value_type", "value", "reference", "food_type", "min_limit", "max_limit", "passed", "warning", "recorded_by", "comment", "evidence_path", "retest_of_id",
                  "reviewed_by", "reviewed_at", "start_reading_id", "cooked_from_id", "rejected_by", "rejected_at", "reject_reason", "probe_id", "late_minutes")
ACTION_FIELDS = ("id", "reading_id", "action", "taken_by", "taken_at", "retest_due_at", "status", "resolved_at",
                 "escalated_at")


class ReadingIn(BaseModel):
    equipment_id: int
    schedule_id: int
    value: Decimal | None = Field(default=None, ge=-100000, le=100000)
    answer: str | None = Field(default=None, max_length=500)
    reference: str | None = Field(default=None, max_length=120)
    food_type: str | None = Field(default=None, max_length=40)  # a check with limits by food type: which type
    lot_ids: list[int] = Field(default_factory=list, max_length=20)
    comment: str | None = Field(default=None, max_length=1000)
    evidence_path: str | None = None
    corrective_action: str | None = Field(default=None, max_length=1000)
    retest_of_id: int | None = None
    start_reading_id: int | None = None
    cooked_from_id: int | None = None  # a cooling time in: the cooking reading this dish came from
    probe_id: int | None = None  # the thermometer used; it must be in calibration
    ready_after_minutes: int | None = Field(default=None, ge=30, le=20160)  # a time in: this item's own time before the time out is due
    recorded_at: datetime | None = None  # defrosting, cooling and reheating logs only: when it was really done, if it was entered later
    latitude: float | None = Field(default=None, ge=-90, le=90)  # where it was recorded; checked against the work area when one is set
    longitude: float | None = Field(default=None, ge=-180, le=180)
    accuracy: float | None = Field(default=None, ge=0, le=100000)


class CommentIn(BaseModel):
    comment: str | None = Field(default=None, max_length=300)


class ReviewManyIn(BaseModel):
    reading_ids: list[int] = Field(min_length=1, max_length=200)
    comment: str | None = Field(default=None, max_length=300)  # why it is approved, kept for the approvals report


class BatchItem(BaseModel):
    schedule_id: int
    value: Decimal | None = Field(default=None, ge=-100000, le=100000)
    answer: str | None = Field(default=None, max_length=500)
    reference: str | None = Field(default=None, max_length=120)
    food_type: str | None = Field(default=None, max_length=40)
    lot_ids: list[int] = Field(default_factory=list, max_length=20)
    comment: str | None = Field(default=None, max_length=1000)
    evidence_path: str | None = None
    corrective_action: str | None = Field(default=None, max_length=1000)
    ready_after_minutes: int | None = Field(default=None, ge=30, le=20160)
    recorded_at: datetime | None = None


class BatchIn(BaseModel):
    equipment_id: int
    start_reading_id: int | None = None
    cooked_from_id: int | None = None  # a cooling time in: the cooking reading these items came from
    probe_id: int | None = None  # one thermometer for the whole visit
    readings: list[BatchItem] = Field(min_length=1, max_length=20)
    latitude: float | None = Field(default=None, ge=-90, le=90)  # where it was recorded; checked against the work area when one is set
    longitude: float | None = Field(default=None, ge=-180, le=180)
    accuracy: float | None = Field(default=None, ge=0, le=100000)


class ActionIn(BaseModel):
    action: str = Field(min_length=5, max_length=1000)


class NoRetestIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    note: str | None = Field(default=None, max_length=500)


def _equipment_for(db: Session, user: User, equipment_id: int) -> Equipment:
    eq = db.get(Equipment, equipment_id)
    if not eq:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Monitoring point not found")
    check_location(user, db, eq.location_id)
    if not may_record(user, eq):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This log is not open to your job title")
    return eq


def _visible_equipment(db: Session, user: User, location_id: int | None) -> list[Equipment]:
    stmt = select(Equipment).where(Equipment.active.is_(True))
    allowed = scoped_locations(user, db)
    if location_id is not None:
        check_location(user, db, location_id)
        stmt = stmt.where(Equipment.location_id == location_id)
    elif allowed is not None:
        stmt = stmt.where(Equipment.location_id.in_(allowed))
    return [eq for eq in db.scalars(stmt.order_by(Equipment.location_id, Equipment.code)) if may_record(user, eq)]


def _latest_action(db: Session, reading_id: int) -> CorrectiveAction | None:
    return db.scalar(select(CorrectiveAction).where(CorrectiveAction.reading_id == reading_id)
                     .order_by(CorrectiveAction.id.desc()))


def _latest_actions(db: Session, reading_ids: list[int]) -> dict[int, CorrectiveAction]:
    """The newest corrective action of each reading from one query, keyed by reading id."""
    if not reading_ids:
        return {}
    rows = db.scalars(select(CorrectiveAction).where(CorrectiveAction.reading_id.in_(reading_ids)).order_by(CorrectiveAction.id))
    return {action.reading_id: action for action in rows}


def _lots_of(db: Session, reading_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {i: [] for i in reading_ids}
    if reading_ids:
        for reading_id, lot_id, code, item, pack in db.execute(
                select(ReadingLot.reading_id, Lot.id, Lot.code, FoodItem.name, Lot.pack_description).join(Lot, Lot.id == ReadingLot.lot_id)
                .join(FoodItem, FoodItem.id == Lot.food_item_id).where(ReadingLot.reading_id.in_(reading_ids)).order_by(Lot.id)):
            out[reading_id].append({"id": lot_id, "code": code, "item": item, "pack": pack})
    return out


def _opened_at(db: Session, readings: list[TemperatureReading]) -> dict[int, datetime]:
    """When the time in of each time-out reading was recorded, so the real time between them can be shown."""
    ids = {r.start_reading_id for r in readings if r.start_reading_id}
    return dict(db.execute(select(TemperatureReading.id, TemperatureReading.recorded_at).where(TemperatureReading.id.in_(ids or {0}))).all())


def _waiting_ids(db: Session, readings: list[TemperatureReading]) -> set[int]:
    """The time-in readings among these that have no time out yet."""
    ids = [r.id for r in readings if not r.rejected_at and r.schedule_id]
    if not ids:
        return set()
    start_schedules = set(db.scalars(select(EquipmentSchedule.id).where(EquipmentSchedule.id.in_({r.schedule_id for r in readings if r.schedule_id}), EquipmentSchedule.phase == "start")))
    starts = [r.id for r in readings if not r.rejected_at and r.schedule_id in start_schedules]
    closed = set(db.scalars(select(TemperatureReading.start_reading_id).where(TemperatureReading.start_reading_id.in_(starts or [0]), TemperatureReading.rejected_at.is_(None))))
    return {i for i in starts if i not in closed}


def _serialize_readings(db: Session, readings: list[TemperatureReading], names: dict[int, str]) -> list[dict]:
    actions = _latest_actions(db, [r.id for r in readings])
    lots = _lots_of(db, [r.id for r in readings])
    opened = _opened_at(db, readings)
    links = capa.by_reading(db, readings)
    out = [_serialize_reading(db, r, names, actions, lots[r.id], links) for r in readings]
    waiting = _waiting_ids(db, readings)
    for reading, item in zip(readings, out):
        item["waiting_for_time_out"] = reading.id in waiting
        started = opened.get(reading.start_reading_id) if reading.start_reading_id else None
        item["open_minutes"] = int((reading.recorded_at - started).total_seconds() // 60) if started else None
    return out


def _cooked_from(db: Session, reading_id: int | None) -> dict | None:
    """The cooking reading a cooling entry came from, so the cooking, cooling and reheating records read as one chain."""
    if not reading_id:
        return None
    src = db.get(TemperatureReading, reading_id)
    if src is None:
        return None
    return {"id": src.id, "kind": db.scalar(select(Equipment.kind).where(Equipment.id == src.equipment_id)), "reference": src.reference, "value": float(src.value) if src.value is not None else None, "unit": src.unit,
            "recorded_at": iso(src.recorded_at), "passed": src.passed, "point": db.scalar(select(Equipment.name).where(Equipment.id == src.equipment_id))}


def _serialize_reading(db: Session, reading: TemperatureReading, names: dict[int, str],
                       actions: dict[int, CorrectiveAction] | None = None, lots: list[dict] | None = None, links: dict[int, dict] | None = None) -> dict:
    out = row(reading, *READING_FIELDS)
    out["probe"] = db.scalar(select(Probe.code).where(Probe.id == reading.probe_id)) if reading.probe_id else None
    out["lots"] = lots if lots is not None else _lots_of(db, [reading.id])[reading.id]
    out["recorded_by_name"] = names.get(reading.recorded_by)
    out["reviewed_by_name"] = names.get(reading.reviewed_by)
    out["rejected_by_name"] = names.get(reading.rejected_by)
    out["display"] = describe(reading)
    action = actions.get(reading.id) if actions is not None else _latest_action(db, reading.id)
    out["corrective_action"] = row(action, *ACTION_FIELDS) if action else None
    out["cooked_from"] = _cooked_from(db, reading.cooked_from_id)
    out["capa"] = (links if links is not None else capa.by_reading(db, [reading])).get(reading.id)  # the CAPA this failure belongs to, if any
    return out


def _names(db: Session, user_ids: set[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    rows = db.execute(select(Employee.user_id, Employee.full_name).where(Employee.user_id.in_(user_ids))).all()
    return dict(rows)


@router.get("/equipment")
def equipment_for_recording(location_id: int | None = None, user: User = Depends(require("temp.view")),
                            db: Session = Depends(get_db)):
    return [serialize_equipment(db, eq) for eq in _visible_equipment(db, user, location_id)]


@router.get("/due")
def due(location_id: int | None = None, user: User = Depends(require("temp.view")), db: Session = Depends(get_db)):
    return due_checks(db, _visible_equipment(db, user, location_id), timeutil.utc_now())


@router.get("/batches")
def in_house_batches(location_id: int | None = None, days: int = Query(batches.STORAGE_DAYS, ge=1, le=90), user: User = Depends(require("temp.view")),
                     db: Session = Depends(get_db)):
    """Dishes cooked in house and cooled recently, to choose from when they are reheated or defrosted instead of typing the name again."""
    return batches.in_storage(db, _visible_equipment(db, user, location_id), days)


@router.get("/batch-trace")
def batch_trace(label: str = Query(min_length=1, max_length=120), location_id: int = Query(), user: User = Depends(require("temp.view")), db: Session = Depends(get_db)):
    """One dish from the Cooking log through Cooling, Defrosting and Reheating, in order, with how each step was joined to it."""
    out = batches.trace(db, _visible_equipment(db, user, location_id), location_id, label)
    names = _names(db, {x["recorded_by"] for x in out["steps"] if x["recorded_by"]})
    for step in out["steps"]:
        step["recorded_by_name"] = names.get(step.pop("recorded_by"))
    return out


@router.get("/unlinked")
def unlinked_batches(location_id: int = Query(), days: int = Query(30, ge=1, le=120), user: User = Depends(require("temp.view")), db: Session = Depends(get_db)):
    """Reheating and Defrosting entries naming a dish that is joined to no cooled batch, so a manager can find a typo or a dish cooked elsewhere."""
    out = batches.unlinked(db, _visible_equipment(db, user, location_id), location_id, days)
    names = _names(db, {x["recorded_by"] for x in out if x["recorded_by"]})
    for item in out:
        item["recorded_by_name"] = names.get(item.pop("recorded_by"))
    return out


@router.get("/cooked")
def cooked_items(location_id: int | None = None, days: int = Query(2, ge=1, le=7), user: User = Depends(require("temp.view")), db: Session = Depends(get_db)):
    """Items recorded in a Cooking log recently, to choose from when they go into the Cooling log instead of typing the name again."""
    points = {e.id: e for e in _visible_equipment(db, user, location_id) if e.kind == "Cooking"}
    if not points:
        return []
    rows = db.scalars(select(TemperatureReading).where(TemperatureReading.equipment_id.in_(points), TemperatureReading.reference.is_not(None), TemperatureReading.value.is_not(None),
                                                       TemperatureReading.rejected_at.is_(None), TemperatureReading.recorded_at >= timeutil.utc_now() - timedelta(days=days))
                      .order_by(TemperatureReading.recorded_at.desc(), TemperatureReading.id.desc()).limit(200)).all()
    cooling = set(db.scalars(select(TemperatureReading.cooked_from_id).where(TemperatureReading.cooked_from_id.in_([r.id for r in rows]), TemperatureReading.rejected_at.is_(None)))) if rows else set()
    return [{"id": r.id, "reference": r.reference, "value": float(r.value), "unit": r.unit, "passed": r.passed, "point": points[r.equipment_id].name, "location_id": r.location_id,
             "recorded_at": iso(r.recorded_at), "cooling_started": r.id in cooling} for r in rows]


@router.get("/pending")
def pending(location_id: int | None = None, user: User = Depends(require("temp.view")), db: Session = Depends(get_db)):
    return pending_entries(db, _visible_equipment(db, user, location_id), timeutil.utc_now())


def _entry_started(db: Session, eq: Equipment, sched: EquipmentSchedule, start_reading_id: int | None) -> TemperatureReading | None:
    """The time-in reading a time-out closes; none for a check that is not a time out."""
    if sched.phase != "finish":
        return None
    start = db.get(TemperatureReading, start_reading_id) if start_reading_id else None
    if not start or start.rejected_at or start.equipment_id != eq.id or db.scalar(select(EquipmentSchedule.phase).where(EquipmentSchedule.id == start.schedule_id)) != "start":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose the entry this time out belongs to")
    if db.scalar(select(TemperatureReading.id).where(TemperatureReading.start_reading_id == start.id, TemperatureReading.schedule_id == sched.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "The time out is already recorded for this entry")
    if sched.max_open_minutes:  # a stage of a cooling log: the earlier stages come first
        earlier = db.scalars(select(EquipmentSchedule).where(
            EquipmentSchedule.equipment_id == eq.id, EquipmentSchedule.active.is_(True), EquipmentSchedule.phase == "finish",
            EquipmentSchedule.max_open_minutes < sched.max_open_minutes))
        for stage in earlier:
            if not db.scalar(select(TemperatureReading.id).where(TemperatureReading.start_reading_id == start.id, TemperatureReading.schedule_id == stage.id,
                                                                 TemperatureReading.rejected_at.is_(None))):
                raise HTTPException(status.HTTP_409_CONFLICT, f"Record \"{stage.stage}\" first")
    return start


def _lots_used(db: Session, user: User, sched: EquipmentSchedule, body: ReadingIn, start: TemperatureReading | None) -> list[Lot]:
    """The food lots a check names: chosen on the form, or carried over from the time-in entry it closes."""
    if start is not None and not body.lot_ids:
        return list(db.scalars(select(Lot).join(ReadingLot, ReadingLot.lot_id == Lot.id).where(ReadingLot.reading_id == start.id).order_by(Lot.id)))
    if not body.lot_ids and body.retest_of_id is not None:
        return list(db.scalars(select(Lot).join(ReadingLot, ReadingLot.lot_id == Lot.id).where(ReadingLot.reading_id == body.retest_of_id).order_by(Lot.id)))
    if not body.lot_ids:
        if sched.trace_lots and not (body.reference or "").strip():  # food not received as a lot can be named in words instead
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{sched.stage}: choose the food lot or lots this check is about, or type what it is")
        return []
    found = {lot.id: lot for lot in db.scalars(select(Lot).where(Lot.id.in_(set(body.lot_ids))))}
    missing = set(body.lot_ids) - set(found)
    if missing:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown food lot")
    now = timeutil.utc_now()
    for lot in found.values():
        check_location(user, db, lot.location_id)
        reason = usable(lot, now)
        if reason:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{sched.stage}: {reason}")
    return [found[i] for i in dict.fromkeys(body.lot_ids)]


def _record(db: Session, user: User, body: ReadingIn, at: datetime | None = None) -> TemperatureReading:
    """`at` backdates the reading, only for entries made from a lot (a defrost logged late); the public endpoints always record now."""
    eq = _equipment_for(db, user, body.equipment_id)
    if not eq.active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This monitoring point is inactive")
    require_scan(db, user, "equipment", eq.id, "scan.monitoring_required", eq.name, ("location", eq.location_id))  # the location code counts too
    sched = db.get(EquipmentSchedule, body.schedule_id)
    if not sched or sched.equipment_id != eq.id or not sched.active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown check for this monitoring point")
    if sched.value_type in ("signature", "image") and not is_valid_evidence(body.answer):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{sched.stage}: add the {sched.value_type}")
    opens = closed_until(db, eq, sched, timeutil.utc_now()) if body.retest_of_id is None else None
    if opens:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{sched.stage} opens at {timeutil.to_local(opens, db.get(Location, eq.location_id).timezone):%H:%M}")
    if body.retest_of_id is None and already_recorded(db, eq, sched, timeutil.utc_now()):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{sched.stage} is already recorded for this time")
    if sched.value_type == "number" and sched.min_value is None and sched.max_value is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Limits are not configured for this check")
    try:
        limits = food_limits_for(sched, body.food_type)
        value, answer, passed = judge(sched, body.value.quantize(Decimal("0.01")) if body.value is not None else None, body.answer, limits)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{sched.stage}: {exc}") from None
    start = _entry_started(db, eq, sched, body.start_reading_id)
    if body.recorded_at is not None:  # entered later than it was done: only for logs with no running clock, and reheating, whose time in and time out are real times
        if eq.kind not in DATED_KINDS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only defrosting, cooling and reheating entries can be given an earlier time")
        moment = body.recorded_at.astimezone(timezone.utc).replace(tzinfo=None) if body.recorded_at.tzinfo else body.recorded_at
        now_utc = timeutil.utc_now()
        if moment > now_utc + timedelta(minutes=2):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "The time cannot be in the future")
        if moment < now_utc - timedelta(days=7) or (start is not None and moment < start.recorded_at):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "The time must be within the last 7 days and after the time in")
        at = moment
    cooked = None
    cooked_day = None  # a cooling time in that comes from a cooking record is named with the day it was cooked, not the day it was cooled
    if body.cooked_from_id is not None:
        cooked = db.get(TemperatureReading, body.cooked_from_id)
        follows = eq.kind in batches.FOLLOW_KINDS  # a reheating or defrosting time in continues a cooled batch; a cooling time in comes from a cooking record
        if sched.phase != "start" or not (follows or eq.kind == batches.BATCH_KIND):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only a time in can come from an earlier record")
        source = db.execute(select(Equipment.kind, EquipmentSchedule.phase).select_from(TemperatureReading).join(Equipment, Equipment.id == TemperatureReading.equipment_id).join(
            EquipmentSchedule, EquipmentSchedule.id == TemperatureReading.schedule_id).where(TemperatureReading.id == body.cooked_from_id)).first()
        if follows:
            if not cooked or cooked.rejected_at or cooked.location_id != eq.location_id or source != (batches.BATCH_KIND, "start"):
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a batch from the Cooling log of this location")
            body.reference = body.reference or cooked.reference
        else:
            if not cooked or cooked.rejected_at or cooked.location_id != eq.location_id or not source or source[0] != batches.COOKING_KIND:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose an item from the Cooking log of this location")
            if not body.lot_ids:
                body.reference = cooked.reference  # the cooking record's own name, so the two steps cannot drift apart
            cooked_day = cooked.recorded_at
    lots = _lots_used(db, user, sched, body, start)
    if eq.kind == "Defrosting" and sched.phase == "start" and body.retest_of_id is None and not FROM_LOT.get():
        for lot in lots:  # one defrost, one record: a lot already thawed cannot be put into defrosting again
            logged = lot.condition == "thawed" and lot.thawed_at is not None and db.scalar(  # its defrost already has a time in in this log
                select(TemperatureReading.id).join(ReadingLot, ReadingLot.reading_id == TemperatureReading.id).join(EquipmentSchedule, EquipmentSchedule.id == TemperatureReading.schedule_id).join(
                    Equipment, Equipment.id == TemperatureReading.equipment_id).where(ReadingLot.lot_id == lot.id, Equipment.kind == "Defrosting", EquipmentSchedule.phase == "start",
                    TemperatureReading.rejected_at.is_(None), TemperatureReading.recorded_at >= lot.thawed_at - timedelta(minutes=5)).limit(1))
            if logged:
                since = timeutil.local_text(lot.thawed_at, db.get(Location, lot.location_id).timezone)
                raise HTTPException(status.HTTP_409_CONFLICT, f"{lot.code} is already defrosting or defrosted (time in {since}). Record its time out instead, or use the portions cut from it")
        if not lots and body.cooked_from_id is None and (body.reference or "").strip() and len((body.comment or "").strip()) < 5:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose the lot. If this food is not a lot, say why in the comment (for example: made in the kitchen, not received)")
    reference = ", ".join(lot.code for lot in lots)[:120] if lots else (start.reference if start else (body.reference or "").strip() or None)
    if reference and not lots and sched.phase is None and eq.kind == batches.COOKING_KIND and body.retest_of_id is None:
        reference = batches.label_for(db, eq.location_id, reference, at or timeutil.utc_now())  # a dish cooked in house: name, day cooked and a number, from the start
    if reference and not lots and sched.phase == "start" and eq.kind == batches.BATCH_KIND and body.retest_of_id is None:
        reference = batches.label_for(db, eq.location_id, reference, cooked_day or at or timeutil.utc_now())  # a dish cooked in house: name, day made and a number
    if reference and not lots and sched.phase == "start" and eq.kind in batches.FOLLOW_KINDS and cooked is None and body.retest_of_id is None:
        found = batches.start_of_batch(db, eq.location_id, reference)  # a typed name that is exactly a cooled batch joins it
        if found:
            cooked = found
    if sched.require_reference and reference is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Enter the batch, lot or product reference for this check")
    if body.evidence_path and not is_valid_evidence(body.evidence_path):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown evidence file")

    try:
        probe = calibration.probe_for_reading(db, eq, sched, body.probe_id, timeutil.utc_now())
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{sched.stage}: {exc}") from None

    original_action = None
    if body.retest_of_id is not None:
        original = db.get(TemperatureReading, body.retest_of_id)
        if not original or original.equipment_id != eq.id or original.schedule_id != sched.id or original.passed:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "A retest must refer to a failed reading of the same check")
        if original.rejected_at:
            raise HTTPException(status.HTTP_409_CONFLICT, "That reading was rejected; record the check again instead of retesting it")
        if db.scalar(select(TemperatureReading.id).where(TemperatureReading.retest_of_id == original.id, TemperatureReading.rejected_at.is_(None))):
            raise HTTPException(status.HTTP_409_CONFLICT, "This reading has already been retested")
        original_action = _latest_action(db, original.id)
        if not original_action or original_action.status != "retest_due":
            raise HTTPException(status.HTTP_409_CONFLICT, "Record the corrective action before retesting")

    now = at or timeutil.utc_now()
    for lot in lots:  # a check on a lot cannot be dated before the lot was received
        if now < lot.created_at - timedelta(minutes=2):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The time cannot be before {lot.code} was received ({timeutil.local_text(lot.created_at, db.get(Location, eq.location_id).timezone)})")
    reading = TemperatureReading(
        equipment_id=eq.id, schedule_id=sched.id, location_id=eq.location_id, recorded_at=now, stage=sched.stage,
        source=sched.source, parameter=sched.parameter, unit=sched.unit, value_type=sched.value_type, value=value,
        answer=answer, reference=reference, food_type=body.food_type if limits else None, min_limit=limits[0] if limits else sched.min_value, max_limit=limits[1] if limits else sched.max_value, passed=passed, warning=warns(sched, value, passed),
        recorded_by=user.id, comment=body.comment, evidence_path=body.evidence_path, probe_id=probe.id if probe else None, retest_of_id=body.retest_of_id,
        start_reading_id=start.id if start else None, cooked_from_id=cooked.id if cooked else None, expected_minutes=body.ready_after_minutes if sched.phase == "start" and eq.kind not in UNTIMED_KINDS else None,
        late_minutes=late_minutes_for(db, eq, sched, now) if body.retest_of_id is None and at is None else None)
    db.add(reading)
    db.flush()
    db.add_all(ReadingLot(reading_id=reading.id, lot_id=lot.id) for lot in lots)
    if eq.kind == "Defrosting" and lots and body.retest_of_id is None and value is not None:  # the lot follows its log
        from .lots import defrost_from_log, finish_from_log
        if sched.phase == "start":
            defrost_from_log(db, user, lots, value, at)
        elif sched.phase == "finish":
            finish_from_log(db, user, lots, value, at)

    if original_action and passed:
        resolve_chain(db, reading, now)
    elif original_action:
        original_action.status = "retest_failed"
    if not passed:
        _open_failure(db, user, eq, reading, body.corrective_action, now)
    elif reading.warning:
        notify(db, approvers.audience(db, eq, recipients(db, eq.location_id, SUPERVISOR, category="monitoring")), "monitoring_warning",
               f"Approaching the limit: {eq.name} ({reading.stage}) {describe(reading)}",
               key=f"temp_warn:{reading.id}", body=f"Passed, but close to the limit ({reading.min_limit or '-'} to {reading.max_limit or '-'} {reading.unit or ''}).".replace("  ", " "),
               priority="high", location_id=eq.location_id, link="/monitoring")
    if eq.approvers and sched.phase != "start":  # the people named to review this log are told there is something to review once an entry is complete (a time in waits for its time out): one alert per log per hour, not one per reading
        notify(db, [u for u in approvers.active_ids(db, eq.approvers) if u != user.id], "review_needed", f"Review: {eq.name} readings",
               key=f"review:{eq.id}:{now:%Y%m%d%H}", body=f"{reading.stage}: {describe(reading)} recorded and waiting for your review.",
               location_id=eq.location_id, link="/tasks")
    return reading


@router.post("/readings", status_code=201)
def record_reading(body: ReadingIn, user: User = Depends(require("temp.record")), db: Session = Depends(get_db)):
    enforce_work_area(db, body.latitude, body.longitude, body.accuracy, "record monitoring logs", "monitoring")  # not from home
    reading = _record(db, user, body)
    db.commit()
    return _serialize_reading(db, reading, _names(db, {reading.recorded_by}))


def _require_whole_cycle(db: Session, user: User, body: "BatchIn") -> None:
    """Every required question of the form being filled in must be answered or already recorded for this time; optional ones may be left out."""
    eq = _equipment_for(db, user, body.equipment_id)
    sent = {r.schedule_id for r in body.readings}
    active = list(db.scalars(select(EquipmentSchedule).where(EquipmentSchedule.equipment_id == eq.id, EquipmentSchedule.active.is_(True))))
    now = timeutil.utc_now()

    def when(s: EquipmentSchedule) -> tuple:
        return (s.timing, s.time_of_day, s.interval_minutes, s.weekdays, s.day_of_month, s.phase, s.max_open_minutes)

    groups = {when(s) for s in active if s.id in sent}
    missing = [s.stage for s in active if when(s) in groups and s.required and s.id not in sent and not already_recorded(db, eq, s, now)]
    if missing:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Answer the required questions: {', '.join(missing)}")


@router.post("/readings/batch", status_code=201)
def record_readings(body: BatchIn, user: User = Depends(require("temp.record")), db: Session = Depends(get_db)):
    """Saves every measurement of one cycle (for example wash and rinse) together, or none of them."""
    if len({r.schedule_id for r in body.readings}) != len(body.readings):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A check appears twice")
    enforce_work_area(db, body.latitude, body.longitude, body.accuracy, "record monitoring logs", "monitoring")  # not from home
    _require_whole_cycle(db, user, body)
    readings = [_record(db, user, ReadingIn(equipment_id=body.equipment_id, start_reading_id=body.start_reading_id, cooked_from_id=body.cooked_from_id, probe_id=body.probe_id, **r.model_dump())) for r in body.readings]
    db.commit()
    names = _names(db, {user.id})
    return _serialize_readings(db, readings, names)


def _open_failure(db: Session, user: User, eq: Equipment, reading: TemperatureReading, text: str | None,
                  now: datetime) -> None:
    has_text = bool(text and len(text.strip()) >= 5)
    db.add(CorrectiveAction(
        reading_id=reading.id, action=text.strip() if has_text else "", taken_by=user.id,
        status="retest_due" if has_text else "action_required",
        retest_due_at=now + timedelta(minutes=get_setting(db, "temp.retest_minutes")) if has_text else None))
    answered = {"yes_no": "Answered No", "choice": f"Answered {reading.answer}"}
    limits = answered[reading.value_type] if reading.value_type in answered else f"Limits {reading.min_limit or '-'} to {reading.max_limit or '-'} {reading.unit or ''}".strip()
    notify(db, approvers.audience(db, eq, recipients(db, eq.location_id, SUPERVISOR, MANAGER, category="monitoring")), "monitoring_failed",
           f"Failed {LEVEL_LABEL.get(eq.control_level, '') + ' ' if LEVEL_LABEL.get(eq.control_level) else ''}check: {eq.name} ({reading.stage}) {describe(reading)}",
           key=f"temp_fail:{reading.id}", body=f"{limits}. Corrective action and retest required.",
           priority="critical", location_id=eq.location_id, link="/monitoring", requires_ack=True)
    repeated = failure_count(db, eq.id, now) >= get_setting(db, "temp.repeat_failure_count")
    capa.open_for_failure(db, eq, reading, now, repeated, text.strip() if has_text else "")
    if repeated:
        notify(db, approvers.audience(db, eq, recipients(db, eq.location_id, MANAGER, SUPERVISOR, category="monitoring")), "equipment_maintenance",
               f"Repeated failures: {eq.name} needs review",
               key=f"maint:{eq.id}:{now.date().isoformat()}", priority="high", location_id=eq.location_id,
               link="/settings/monitoring", requires_ack=True)


@router.get("/readings")
def list_readings(equipment_id: int | None = None, location_id: int | None = None, date_from: date | None = None,
                  date_to: date | None = None, passed: bool | None = None, page: int = 1, size: int = 25,
                  user: User = Depends(require("temp.view")), db: Session = Depends(get_db)):
    stmt = select(TemperatureReading)
    allowed = scoped_locations(user, db)
    if location_id is not None:
        check_location(user, db, location_id)
        stmt = stmt.where(TemperatureReading.location_id == location_id)
    elif allowed is not None:
        stmt = stmt.where(TemperatureReading.location_id.in_(allowed))
    if (hidden := hidden_points(db, user)):
        stmt = stmt.where(TemperatureReading.equipment_id.not_in(hidden))  # a log limited to other job titles stays out of this person's list
    if equipment_id is not None:
        stmt = stmt.where(TemperatureReading.equipment_id == equipment_id)
    if passed is not None:
        stmt = stmt.where(TemperatureReading.passed.is_(passed))
    if date_from:
        stmt = stmt.where(TemperatureReading.recorded_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        stmt = stmt.where(TemperatureReading.recorded_at < datetime.combine(date_to + timedelta(days=1),
                                                                            datetime.min.time()))
    total, rows = paginate(db, stmt.order_by(TemperatureReading.recorded_at.desc()), page, size)
    readings = [r[0] for r in rows]
    names = _names(db, {r.recorded_by for r in readings} | {r.reviewed_by for r in readings if r.reviewed_by} | {r.rejected_by for r in readings if r.rejected_by})
    return {"total": total, "items": _serialize_readings(db, readings, names)}


TREND_MAX_DAYS = 90
TREND_MAX_READINGS = 400


@router.get("/trend")
def trend(equipment_id: int, schedule_id: int, days: int = Query(14, ge=1, le=TREND_MAX_DAYS),
          user: User = Depends(require("temp.view")), db: Session = Depends(get_db)):
    """The readings of one number check over the last `days` days, oldest first, with the check's limits and amber levels, for a trend line."""
    eq = _equipment_for(db, user, equipment_id)
    sched = db.get(EquipmentSchedule, schedule_id)
    if not sched or sched.equipment_id != eq.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Check not found")
    if sched.value_type != "number":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only a check that records a number has a trend")
    since = timeutil.utc_now() - timedelta(days=days)
    rows = db.execute(select(TemperatureReading.id, TemperatureReading.recorded_at, TemperatureReading.value, TemperatureReading.passed,
                             TemperatureReading.warning).where(
        TemperatureReading.schedule_id == schedule_id, TemperatureReading.rejected_at.is_(None), TemperatureReading.value.is_not(None),
        TemperatureReading.recorded_at >= since).order_by(TemperatureReading.recorded_at.desc()).limit(TREND_MAX_READINGS + 1)).all()
    limits = {k: (float(v) if (v := getattr(sched, k)) is not None else None) for k in ("min_value", "max_value", "warn_min", "warn_max")}
    return {"equipment": eq.name, "control_level": eq.control_level, "check": sched.stage, "parameter": sched.parameter, "unit": sched.unit,
            "days": days, **limits, "truncated": len(rows) > TREND_MAX_READINGS,
            "points": [{"id": r.id, "recorded_at": r.recorded_at.isoformat() + "Z", "value": float(r.value), "passed": r.passed, "warning": r.warning}
                       for r in reversed(rows[:TREND_MAX_READINGS])]}


def _may_decide_reading(db: Session, user: User, reading: TemperatureReading) -> bool:
    """True when nobody is named to review this log, or the person is one of those named (or a manager)."""
    eq = db.get(Equipment, reading.equipment_id)
    return approvers.may_decide(user, eq.approvers if eq else None)


@router.post("/readings/review")
def review_readings(body: ReviewManyIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """Approves the chosen readings; whoever gets there first approves, and a reading already approved or recorded by you is skipped."""
    now, reviewed = timeutil.utc_now(), []
    for reading in db.scalars(select(TemperatureReading).where(TemperatureReading.id.in_(set(body.reading_ids)))):
        check_location(user, db, reading.location_id)
        if reading.reviewed_at or reading.rejected_at or reading.recorded_by == user.id or not _may_decide_reading(db, user, reading) or waiting_for_time_out(db, reading):
            continue
        reading.reviewed_by, reading.reviewed_at = user.id, now
        record_decision(db, user, "reading", reading.id, True, body.comment)
        reviewed.append(reading.id)
    audit(db, user, "monitoring.review_many", "temperature_reading", None, None, {"reading_ids": sorted(reviewed)})
    db.commit()
    return {"reviewed": len(reviewed), "skipped": len(set(body.reading_ids)) - len(reviewed)}


@router.post("/readings/{reading_id}/review")
def review_reading(reading_id: int, body: CommentIn | None = None, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    reading = db.get(TemperatureReading, reading_id)
    if not reading:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reading not found")
    check_location(user, db, reading.location_id)
    if not _may_decide_reading(db, user, reading):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the people chosen to review this log can decide it")
    if reading.recorded_by == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot review your own reading")
    if reading.reviewed_at or reading.rejected_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "Reading was already reviewed")
    if waiting_for_time_out(db, reading):
        raise HTTPException(status.HTTP_409_CONFLICT, "This time in goes for approval together with its time out. Record the time out first")
    reading.reviewed_by, reading.reviewed_at = user.id, timeutil.utc_now()
    record_decision(db, user, "reading", reading.id, True, body.comment if body else None)
    audit(db, user, "monitoring.review", "temperature_reading", reading.id)
    db.commit()
    return _serialize_reading(db, reading, _names(db, {reading.recorded_by}))


def _has_open_time_out(db: Session, reading: TemperatureReading) -> bool:
    """A time in cannot be rejected while a time out recorded against it still stands."""
    return db.scalar(select(TemperatureReading.id).where(TemperatureReading.start_reading_id == reading.id,
                                                         TemperatureReading.rejected_at.is_(None))) is not None


def _undo_effects(db: Session, reading: TemperatureReading, now: datetime) -> None:
    """A rejected reading no longer counts: its own failure is closed, and a retest it decided is reopened."""
    for action in db.scalars(select(CorrectiveAction).where(CorrectiveAction.reading_id == reading.id,
                                                            CorrectiveAction.status.not_in(CLOSED_ACTIONS))):
        action.status, action.resolved_at = "voided", now
    resolve_alerts(db, reading.id, now)
    if reading.retest_of_id is None:
        return
    reopen_at = now + timedelta(minutes=get_setting(db, "temp.retest_minutes"))
    previous_id = reading.retest_of_id
    while previous_id:
        for action in db.scalars(select(CorrectiveAction).where(CorrectiveAction.reading_id == previous_id)):
            closed_by_it = action.status == "resolved" and action.resolved_at is not None and action.resolved_at >= reading.recorded_at
            if closed_by_it or action.status == "retest_failed":
                action.status, action.resolved_at, action.retest_due_at = "retest_due", None, reopen_at
                db.execute(update(Notification).where(Notification.dedupe_key == f"temp_fail:{previous_id}").values(resolved_at=None))
        previous_id = db.scalar(select(TemperatureReading.retest_of_id).where(TemperatureReading.id == previous_id))


def void_reading(db: Session, user: User, reading: TemperatureReading, reason: str, now: datetime) -> None:
    """Rejects one reading with a reason, as a reviewer would, for a record that a manager's correction has made wrong (for example an undone defrost)."""
    if reading.rejected_at:
        return
    reading.rejected_by, reading.rejected_at, reading.reject_reason = user.id, now, reason.strip()[:300]
    record_decision(db, user, "reading", reading.id, False, reason)
    _undo_effects(db, reading, now)
    capa.note_rejected(db, reading, user, now)


class RejectManyIn(ReviewManyIn):
    reason: str = Field(min_length=5, max_length=300)


@router.post("/readings/reject")
def reject_readings(body: RejectManyIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """Rejects the chosen readings with one reason so they are recorded again; reviewed readings and your own are skipped."""
    now, rejected = timeutil.utc_now(), []
    for reading in db.scalars(select(TemperatureReading).where(TemperatureReading.id.in_(set(body.reading_ids)))):
        check_location(user, db, reading.location_id)
        if reading.reviewed_at or reading.rejected_at or reading.recorded_by == user.id or _has_open_time_out(db, reading) or not _may_decide_reading(db, user, reading):
            continue
        reading.rejected_by, reading.rejected_at, reading.reject_reason = user.id, now, body.reason.strip()
        record_decision(db, user, "reading", reading.id, False, body.reason)
        _undo_effects(db, reading, now)
        capa.note_rejected(db, reading, user, now)
        rejected.append(reading)
        notify(db, [reading.recorded_by], "monitoring_rejected", f"Record again: {reading.stage}",
               key=f"reject_reading:{reading.id}", body=body.reason.strip(), priority="high", location_id=reading.location_id, link="/monitoring")
    audit(db, user, "monitoring.reject_many", "temperature_reading", None, None, {"reading_ids": sorted(r.id for r in rejected), "reason": body.reason.strip()})
    db.commit()
    return {"rejected": len(rejected), "skipped": len(set(body.reading_ids)) - len(rejected)}


@router.get("/corrective-actions")
def list_actions(action_status: str | None = Query(None, alias="status"), location_id: int | None = None,
                 user: User = Depends(require("temp.view")), db: Session = Depends(get_db)):
    stmt = select(CorrectiveAction, TemperatureReading).join(
        TemperatureReading, TemperatureReading.id == CorrectiveAction.reading_id)
    allowed = scoped_locations(user, db)
    if location_id is not None:
        check_location(user, db, location_id)
        stmt = stmt.where(TemperatureReading.location_id == location_id)
    elif allowed is not None:
        stmt = stmt.where(TemperatureReading.location_id.in_(allowed))
    stmt = stmt.where(CorrectiveAction.status.not_in(CLOSED_ACTIONS if action_status is None else ()))
    if action_status:
        stmt = stmt.where(CorrectiveAction.status == action_status)
    items = db.execute(stmt.order_by(CorrectiveAction.id.desc()).limit(200)).all()
    return [{**row(a, *ACTION_FIELDS), "equipment_id": r.equipment_id, "schedule_id": r.schedule_id, "stage": r.stage, "display": describe(r),
             "recorded_at": row(r, "recorded_at")["recorded_at"], "location_id": r.location_id} for a, r in items]


def _action_for(db: Session, user: User, action_id: int) -> tuple[CorrectiveAction, TemperatureReading]:
    action = db.get(CorrectiveAction, action_id)
    if not action:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Corrective action not found")
    reading = db.get(TemperatureReading, action.reading_id)
    check_location(user, db, reading.location_id)
    return action, reading


@router.post("/corrective-actions/{action_id}/action")
def record_action(action_id: int, body: ActionIn, user: User = Depends(require("temp.record")),
                  db: Session = Depends(get_db)):
    action, reading = _action_for(db, user, action_id)
    if action.status != "action_required":
        raise HTTPException(status.HTTP_409_CONFLICT, f"Action is {action.status}")
    now = timeutil.utc_now()
    action.action, action.taken_by, action.taken_at = body.action.strip(), user.id, now
    action.status = "retest_due"
    action.retest_due_at = now + timedelta(minutes=get_setting(db, "temp.retest_minutes"))
    capa.add_action(db, reading, body.action)
    db.commit()
    return row(action, *ACTION_FIELDS)


@router.post("/corrective-actions/{action_id}/no-retest")
def no_retest_needed(action_id: int, body: NoRetestIn, user: User = Depends(require("temp.record")),
                     db: Session = Depends(get_db)):
    """The person says no retest is needed and why; it still waits for a reviewer to approve (or send it back), and no retest alert is raised meanwhile."""
    action, reading = _action_for(db, user, action_id)
    if action.status != "retest_due":
        raise HTTPException(status.HTTP_409_CONFLICT, "Record the corrective action first" if action.status == "action_required" else f"Action is {action.status}")
    now = timeutil.utc_now()
    action.action = f"{action.action or ''}\nNo retest needed: {body.reason.strip()}".strip()
    action.status, action.retest_due_at = "retest_waived", None
    audit(db, user, "monitoring.no_retest", "corrective_action", action.id, {"status": "retest_due"}, {"reason": body.reason})
    eq = db.get(Equipment, reading.equipment_id)
    notify(db, [u for u in approvers.audience(db, eq, recipients(db, reading.location_id, SUPERVISOR, MANAGER, category="monitoring")) if u != user.id], "corrective_action_review",
           "No retest needed - approval requested", key=f"noretest:{action.id}:{now.isoformat()}", body=body.reason, priority="high",
           location_id=reading.location_id, link="/monitoring")
    db.commit()
    return row(action, *ACTION_FIELDS)


@router.post("/corrective-actions/{action_id}/decision")
def decide(action_id: int, body: DecisionIn, user: User = Depends(require("temp.review")),
           db: Session = Depends(get_db)):
    action, reading = _action_for(db, user, action_id)
    if not _may_decide_reading(db, user, reading):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the people chosen to review this log can decide it")
    if action.taken_by == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot approve your own corrective action")
    if action.status == "resolved":
        raise HTTPException(status.HTTP_409_CONFLICT, "Action is already resolved")
    now = timeutil.utc_now()
    if body.decision == "approve":
        action.status, action.resolved_at = "resolved", now
        resolve_alerts(db, reading.id, now)
    else:
        if not (body.note and body.note.strip()):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "A note is required when rejecting")
        action.status, action.retest_due_at = "action_required", None
        notify(db, [action.taken_by], "corrective_action_rejected", "Corrective action rejected - redo",
               key=f"reject_action:{action.id}:{now.isoformat()}", body=body.note, priority="high",
               location_id=reading.location_id, link="/monitoring")
    db.add(ApprovalRecord(subject_type="corrective_action", subject_id=action.id, decision=body.decision,
                          decided_by=user.id, reason=body.note))
    audit(db, user, f"monitoring.action_{body.decision}", "corrective_action", action.id, None, {"note": body.note})
    db.commit()
    return row(action, *ACTION_FIELDS)
