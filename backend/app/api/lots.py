from contextvars import ContextVar
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Literal

from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, aliased

from .. import timeutil
from ..audit import audit
from ..config import settings
from ..services.deletion import blockers, delete_if_unused
from ..services.settings import get_setting
from ..db import Base, get_db
from ..deps import check_location, current_user, permissions_of, require, scoped_locations
from ..updates import changes
from ..models import (AuditLog, Employee, Equipment, EquipmentSchedule, FoodItem, Location, Lot, LotEvent, LotLink, PortionName, ReadingLot, Setting, ShelfLifeRule, Supplier,
                      TemperatureReading, User)
from ..pagination import iso, paginate
from ..services import exporters, labels
from ..services.monitoring import describe
from ..services.organization import report_identity, stamp
from ..services.recall import lot_groups
from ..services.traceability import (COLD_CHAIN_KEY, CONDITIONS, RULE_CONDITIONS, GROUPS, STATUSES, LotError, ancestors, balance, child_code, cold_chain_limits,
                                     descendants, expiry_end, family_of, lot_code, parent_count, received_code, received_use_by, shelf_hours, usable, use_by_for)

router = APIRouter(prefix="/api/lots", tags=["food traceability"])

Received = Literal["chilled_raw", "vacuum_chilled", "frozen"]
Group = Literal["poultry", "red_meat", "seafood", "mince", "offal", "game", "dairy", "eggs", "other"]


def any_of(*needed: str):
    """Dependency: 403 unless the user's role grants at least one of the permissions."""

    def dep(user: User = Depends(current_user)) -> User:
        if not set(needed) & permissions_of(user):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Permission denied")
        return user

    return dep


def _clean(value: str | None) -> str | None:
    value = " ".join((value or "").split())
    return value or None


class ReceiveIn(BaseModel):
    food_item_id: int
    location_id: int
    condition: Received
    supplier_id: int
    supplier_lot: str = Field(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._/-]*$")
    produced_on: date | None = None
    expiry_on: date | None = None
    temp_c: Decimal | None = Field(default=None, ge=-60, le=80)
    qty: Decimal | None = Field(default=None, ge=0, le=1000000)
    unit: str | None = Field(default=None, max_length=20)
    pack_count: int | None = Field(default=None, ge=1, le=10000)
    tag_number: str | None = Field(default=None, max_length=60)
    origin: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=500)
    received_at: datetime | None = None  # when it really arrived, if not now (entered later); none means now

    @field_validator("supplier_lot", mode="before")
    @classmethod
    def _tidy_lot(cls, value):
        return " ".join(value.split()) if isinstance(value, str) else value

    @model_validator(mode="after")
    def _dates(self):
        if self.produced_on and self.expiry_on and self.expiry_on < self.produced_on:
            raise ValueError("The expiry date cannot be before the production date")
        return self


class EditIn(ReceiveIn):
    """A received lot corrected after it was made: the same facts as receiving, with the reason, minus where it was received."""
    location_id: int | None = None
    reason: str = Field(min_length=3, max_length=200)


class PartIn(BaseModel):
    description: str = Field(min_length=2, max_length=120)
    count: int = Field(ge=1, le=1000)
    condition: Literal["chilled_raw", "vacuum_chilled", "frozen", "thawed"]
    size: Decimal | None = Field(default=None, gt=0, le=1000000)
    qty: Decimal | None = Field(default=None, ge=0, le=1000000)
    unit: str | None = Field(default=None, max_length=20)
    waste: Decimal | None = Field(default=None, ge=0, le=1000000)
    use_by: datetime | None = None
    keep_supplier_date: bool = False  # no longer accepted: cutting a portion opens the pack, so the in-house limit applies (capped by the supplier's date)
    vacuum_packed: bool = False  # a frozen portion packed under vacuum keeps longer
    marinated: bool = False  # a marinated portion keeps for a shorter time

    @model_validator(mode="after")
    def _measured(self):
        if (self.size is not None or self.waste is not None) and not (self.unit or "").strip():
            raise ValueError("Give the unit of the portion size and waste")
        return self

    @field_validator("description")
    @classmethod
    def _tidy(cls, value: str) -> str:
        return " ".join(value.split())


OUT_OF_FRIDGE_MAX_MINUTES = 120  # CXC 39-1993: chilled food is portioned quickly; beyond two hours out of refrigeration it is not kept


class SplitIn(BaseModel):
    parts: list[PartIn] = Field(min_length=1, max_length=30)
    finish_parent: bool = False
    temp_c: Decimal | None = Field(default=None, ge=-60, le=80)  # core temperature while portioning
    minutes_out: int | None = Field(default=None, ge=0, le=1440)  # time out of refrigeration while portioning


class MixSourceIn(BaseModel):
    lot_id: int
    qty: Decimal = Field(gt=0, le=1000000)  # how much of this lot goes in, in the lot's own unit
    finish: bool = False  # that was all that was left of it


class MixIn(PartIn):
    """A new lot made from several lots (a burger patty from different beef): what went in from each, and the product that comes out."""
    food_item_id: int
    sources: list[MixSourceIn] = Field(min_length=2, max_length=12)


class StatusIn(BaseModel):
    status: Literal["active", "used_up", "discarded", "on_hold"]
    note: str | None = Field(default=None, max_length=300)


class RuleIn(BaseModel):
    food_group: Group
    condition: Literal["chilled_raw", "vacuum_chilled", "frozen", "frozen_vacuum", "marinated", "thawed", "cooked_chilled"]
    hours: int = Field(ge=1, le=8760)
    note: str | None = Field(default=None, max_length=300)


class ColdChainIn(BaseModel):
    condition: Received
    max_c: Decimal = Field(ge=-60, le=30)


class FoodItemIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    food_group: Group


class PortionNameIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    food_item_id: int | None = None


class PortionNameUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    food_item_id: int | None = None
    active: bool | None = None


class FoodItemUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    food_group: Group | None = None
    active: bool | None = None


def _maps(db: Session) -> dict:
    return {"item": dict(db.execute(select(FoodItem.id, FoodItem.name)).all()), "supplier": dict(db.execute(select(Supplier.id, Supplier.name)).all()),
            "location": dict(db.execute(select(Location.id, Location.name)).all()), "tz": dict(db.execute(select(Location.id, Location.timezone)).all()),
            "user": dict(db.execute(select(Employee.user_id, Employee.full_name)).all())}


def _day(value: date | None) -> str:
    return value.strftime("%d %b %Y") if value else ""


def _limited_by_supplier(lot: Lot, maps: dict) -> bool:
    """A portion whose use-by is the supplier's expiry rather than its own in-house shelf life, so the label can say why the date is that one."""
    tz = maps["tz"].get(lot.location_id)
    return bool(lot.kind == "portion" and lot.expiry_on and lot.use_by and tz and lot.use_by == expiry_end(lot.expiry_on, tz))


def _lot(lot: Lot, maps: dict, now: datetime) -> dict:
    return {"id": lot.id, "code": lot.code, "kind": lot.kind, "food_item_id": lot.food_item_id, "item": maps["item"].get(lot.food_item_id),
            "food_group": lot.food_group, "group_label": GROUPS[lot.food_group][0], "condition": lot.condition,
            "condition_label": CONDITIONS[lot.condition] + (", vacuum packed" if lot.vacuum_packed and lot.condition == "frozen" else "") + (", marinated" if lot.marinated else ""), "vacuum_packed": bool(lot.vacuum_packed), "marinated": bool(lot.marinated), "defrost_method": lot.defrost_method, "use_by_limited": _limited_by_supplier(lot, maps), "supplier_id": lot.supplier_id, "supplier": maps["supplier"].get(lot.supplier_id),
            "supplier_lot": lot.supplier_lot, "produced_on": lot.produced_on.isoformat() if lot.produced_on else None,
            "expiry_on": lot.expiry_on.isoformat() if lot.expiry_on else None, "use_by": iso(lot.use_by),
            "past_use_by": bool(lot.use_by and lot.use_by < now), "temp_c": float(lot.temp_c) if lot.temp_c is not None else None,
            "qty": float(lot.qty) if lot.qty is not None else None, "unit": lot.unit, "waste_qty": float(lot.waste_qty) if lot.waste_qty is not None else None,
            "pack_count": lot.pack_count, "packs_used": lot.packs_used or 0, "packs_left": (lot.pack_count - (lot.packs_used or 0)) if lot.pack_count else None,
            "pack_description": lot.pack_description, "tag_number": lot.tag_number, "origin": lot.origin, "location_id": lot.location_id,
            "location": maps["location"].get(lot.location_id), "status": lot.status, "note": lot.note,
            "created_by_name": maps["user"].get(lot.created_by), "created_at": iso(lot.created_at), "thawed_at": iso(lot.thawed_at), "refrozen": bool(lot.refrozen)}


def _scoped(stmt, user: User, db: Session):
    allowed = scoped_locations(user, db)
    return stmt if allowed is None else stmt.where(Lot.location_id.in_(allowed))


def _get(db: Session, user: User, lot_id: int) -> Lot:
    lot = db.get(Lot, lot_id)
    if not lot:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lot not found")
    check_location(user, db, lot.location_id)
    return lot


def _initials(name: str | None) -> str:
    return "".join(part[0] for part in (name or "").split()[:2]).upper()


def _plain(qty: Decimal) -> str:
    """A quantity without trailing zeros: 6.70 as 6.7 and 2600.00 as 2600."""
    return f"{qty.normalize():f}"


def _in_all(qty: Decimal | None, unit: str | None) -> str:
    """An amount in the unit that reads best, 4800 g as 4.8 kg."""
    if qty is None:
        return ""
    name = (unit or "").strip().lower()
    if name in ("g", "ml") and qty >= 1000:
        return f"{_plain(qty / 1000)} {'kg' if name == 'g' else 'l'}"
    return f"{_plain(qty)} {unit or ''}".strip()


def _label(lot: Lot, maps: dict, style: str = "container", froze: tuple[datetime, int] | None = None, cycles: int = 1) -> dict:
    tz = maps["tz"][lot.location_id]
    portion = lot.kind == "portion"
    amount = " ".join(part for part in (_plain(lot.qty) if lot.qty is not None else "", lot.unit or "") if part)
    if portion and style == "pack":
        detail = lot.pack_description or ""
    elif portion:
        detail = f"{lot.pack_count} x {lot.pack_description}" if lot.pack_count and lot.pack_description else (lot.pack_description or "")
        if lot.pack_count and lot.pack_description and lot.qty is not None:
            detail += f", {_in_all(lot.qty, lot.unit)} in all"
    else:
        detail = ", ".join(part for part in (amount, f"tag {lot.tag_number}" if lot.tag_number else "") if part)
    return {"code": lot.code, "item": maps["item"].get(lot.food_item_id) or "", "detail": detail, "warning": "Refrozen" if lot.refrozen and lot.condition == "frozen" else "", "condition": (CONDITIONS[lot.condition] + (", keep chilled" if lot.condition == "thawed" else "")) + (", marinated" if lot.marinated else "") + (", possibly refrozen" if lot.refrozen else "") + (f", defrosted {cycles} times" if cycles > 1 else ""),  # defrosted food is held chilled: the outlet reads it on the label
            "supplier": maps["supplier"].get(lot.supplier_id) or "", "supplier_lot": lot.supplier_lot or "", "produced": _day(lot.produced_on),
            "expiry": _day(lot.expiry_on), "expiry_limits": _limited_by_supplier(lot, maps), "stamp_label": "Frozen again" if froze else "Defrosted" if lot.thawed_at else "Portioned" if portion else "Received",
            "stamped": (timeutil.local_text if lot.thawed_at and not froze else timeutil.local_day)(froze[0] if froze else lot.thawed_at or lot.created_at, tz), "by": _initials(maps["user"].get(froze[1] if froze else lot.thawed_by or lot.created_by)),
            "use_by": (timeutil.local_day if lot.condition == "frozen" else timeutil.local_text)(lot.use_by, tz), "location": maps["location"].get(lot.location_id) or "", "origin": lot.origin or ""}


@router.get("/rules")
def list_rules(user: User = Depends(any_of("lot.view", "lot.receive", "lot.split", "lot.manage")), db: Session = Depends(get_db)):
    rules = db.scalars(select(ShelfLifeRule).order_by(ShelfLifeRule.food_group, ShelfLifeRule.condition))
    return {"groups": [{"key": k, "label": v[0]} for k, v in GROUPS.items()], "conditions": [{"key": k, "label": v} for k, v in RULE_CONDITIONS.items()],
            "rules": [{"id": r.id, "food_group": r.food_group, "condition": r.condition, "hours": r.hours, "note": r.note} for r in rules],
            "cold_chain": cold_chain_limits(db)}


@router.put("/cold-chain")
def save_cold_chain(body: ColdChainIn, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    """The warmest arrival temperature a delivery may have before it is held; applies to deliveries received from now on."""
    before = cold_chain_limits(db)
    limits = {**before, body.condition: float(body.max_c)}
    row = db.get(Setting, COLD_CHAIN_KEY)
    if row:
        row.value = {"v": limits}
    else:
        db.add(Setting(key=COLD_CHAIN_KEY, value={"v": limits}))
    db.flush()
    audit(db, user, "lot.cold_chain_save", "setting", None, {body.condition: before[body.condition]}, {body.condition: limits[body.condition]})
    db.commit()
    return {"cold_chain": limits}


@router.put("/rules")
def save_rule(body: RuleIn, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    rule = db.scalar(select(ShelfLifeRule).where(ShelfLifeRule.food_group == body.food_group, ShelfLifeRule.condition == body.condition))
    before = rule.hours if rule else None
    if rule:
        rule.hours, rule.note = body.hours, _clean(body.note)
    else:
        rule = ShelfLifeRule(food_group=body.food_group, condition=body.condition, hours=body.hours, note=_clean(body.note))
        db.add(rule)
    db.flush()
    audit(db, user, "lot.rule_save", "shelf_life_rule", rule.id, {"hours": before}, {"group": body.food_group, "condition": body.condition, "hours": body.hours})
    db.commit()
    return {"id": rule.id, "food_group": rule.food_group, "condition": rule.condition, "hours": rule.hours, "note": rule.note}


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: int, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    rule = db.get(ShelfLifeRule, rule_id)
    if not rule:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule not found")
    audit(db, user, "lot.rule_delete", "shelf_life_rule", rule.id, {"group": rule.food_group, "condition": rule.condition, "hours": rule.hours}, None)
    db.delete(rule)
    db.commit()
    return {"deleted": rule_id}


@router.get("/outlets")
def outlets(user: User = Depends(require("lot.split")), db: Session = Depends(get_db)):
    """Every active location food can be issued to, whether or not it is one of the user's own."""
    return [{"id": i, "name": n} for i, n in db.execute(select(Location.id, Location.name).where(Location.active.is_(True)).order_by(Location.name))]


@router.get("/suppliers")
def list_suppliers(user: User = Depends(any_of("lot.view", "lot.receive", "lot.manage")), db: Session = Depends(get_db)):
    """Active food suppliers (food lots come from food suppliers), so receiving does not depend on a stock permission."""
    return [{"id": s.id, "name": s.name} for s in db.scalars(select(Supplier).where(Supplier.active.is_(True), Supplier.category == "food").order_by(Supplier.name))]


def _item_dict(item: FoodItem) -> dict:
    return {"id": item.id, "name": item.name, "food_group": item.food_group, "group_label": GROUPS[item.food_group][0], "active": item.active}


@router.get("/food-items")
def list_food_items(include_inactive: bool = False, user: User = Depends(any_of("lot.view", "lot.receive", "lot.split", "lot.manage")),
                    db: Session = Depends(get_db)):
    stmt = select(FoodItem).order_by(FoodItem.name)
    if not include_inactive:
        stmt = stmt.where(FoodItem.active.is_(True))
    return [_item_dict(i) for i in db.scalars(stmt)]


def _name_free(db: Session, name: str, exclude: int | None = None) -> bool:
    return db.scalar(select(FoodItem.id).where(FoodItem.name.ilike(name), FoodItem.id != (exclude or 0))) is None


@router.post("/food-items", status_code=201)
def create_food_item(body: FoodItemIn, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    name = " ".join(body.name.split())
    if not _name_free(db, name):
        raise HTTPException(status.HTTP_409_CONFLICT, "A food item with that name already exists")
    item = FoodItem(name=name, food_group=body.food_group)
    db.add(item)
    db.flush()
    audit(db, user, "lot.food_item_create", "food_item", item.id, None, {"name": name, "food_group": body.food_group})
    db.commit()
    return _item_dict(item)


@router.put("/food-items/{item_id}")
def update_food_item(item_id: int, body: FoodItemUpdate, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    item = db.get(FoodItem, item_id)
    if not item:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Food item not found")
    data = changes(body, FoodItem)
    if "name" in data:
        data["name"] = " ".join(data["name"].split())
        if not _name_free(db, data["name"], item.id):
            raise HTTPException(status.HTTP_409_CONFLICT, "A food item with that name already exists")
    for key, value in data.items():
        setattr(item, key, value)
    audit(db, user, "lot.food_item_update", "food_item", item.id, None, data)
    db.commit()
    return _item_dict(item)


def _portion_dict(portion: PortionName, items: dict[int, str]) -> dict:
    return {"id": portion.id, "name": portion.name, "food_item_id": portion.food_item_id, "food_item": items.get(portion.food_item_id), "active": portion.active}


def _portion_taken(db: Session, name: str, exclude: int | None = None) -> bool:
    return db.scalar(select(PortionName.id).where(func.lower(PortionName.name) == name.lower(), PortionName.id != (exclude or 0))) is not None


def _known_food_item(db: Session, food_item_id: int | None) -> None:
    if food_item_id is not None and not db.get(FoodItem, food_item_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown food item")


@router.get("/portion-names")
def list_portion_names(include_inactive: bool = False, user: User = Depends(any_of("lot.view", "lot.receive", "lot.split", "lot.manage")),
                       db: Session = Depends(get_db)):
    stmt = select(PortionName).order_by(PortionName.name)
    if not include_inactive:
        stmt = stmt.where(PortionName.active.is_(True))
    items = dict(db.execute(select(FoodItem.id, FoodItem.name)).all())
    return [_portion_dict(p, items) for p in db.scalars(stmt)]


@router.post("/portion-names", status_code=201)
def create_portion_name(body: PortionNameIn, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    name = " ".join(body.name.split())
    if _portion_taken(db, name):
        raise HTTPException(status.HTTP_409_CONFLICT, "A portion name like that already exists")
    _known_food_item(db, body.food_item_id)
    portion = PortionName(name=name, food_item_id=body.food_item_id)
    db.add(portion)
    db.flush()
    audit(db, user, "lot.portion_name_create", "portion_name", portion.id, None, {"name": name, "food_item_id": body.food_item_id})
    db.commit()
    return _portion_dict(portion, dict(db.execute(select(FoodItem.id, FoodItem.name)).all()))


@router.put("/portion-names/{portion_id}")
def update_portion_name(portion_id: int, body: PortionNameUpdate, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    portion = db.get(PortionName, portion_id)
    if not portion:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Portion name not found")
    data = changes(body, PortionName)
    if "name" in data:
        data["name"] = " ".join(data["name"].split())
        if _portion_taken(db, data["name"], portion.id):
            raise HTTPException(status.HTTP_409_CONFLICT, "A portion name like that already exists")
    if "food_item_id" in data:
        _known_food_item(db, data["food_item_id"])
    for key, value in data.items():
        setattr(portion, key, value)
    audit(db, user, "lot.portion_name_update", "portion_name", portion.id, None, data)
    db.commit()
    return _portion_dict(portion, dict(db.execute(select(FoodItem.id, FoodItem.name)).all()))


@router.delete("/portion-names/{portion_id}")
def delete_portion_name(portion_id: int, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    portion = db.get(PortionName, portion_id)
    if not portion:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Portion name not found")
    audit(db, user, "lot.portion_name_delete", "portion_name", portion_id, {"name": portion.name}, None)
    db.delete(portion)
    db.commit()
    return {"deleted": portion_id}


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=60), limit: int = Query(15, ge=1, le=50),
           user: User = Depends(any_of("lot.view", "lot.split", "temp.record")), db: Session = Depends(get_db)):
    """Active lots matching a typed code or item name, for pickers; those past their use-by are flagged."""
    like = f"%{q.strip()}%"
    stmt = _scoped(select(Lot).join(FoodItem, FoodItem.id == Lot.food_item_id).where(
        Lot.status == "active", or_(Lot.code.ilike(like), FoodItem.name.ilike(like), Lot.supplier_lot.ilike(like), Lot.pack_description.ilike(like))), user, db)
    maps, now = _maps(db), timeutil.utc_now()
    return [{"id": lot.id, "code": lot.code, "item": maps["item"].get(lot.food_item_id), "use_by": iso(lot.use_by), "past_use_by": bool(lot.use_by and lot.use_by < now),
             "condition_label": CONDITIONS[lot.condition], "location": maps["location"].get(lot.location_id), "pack": lot.pack_description, "supplier_lot": lot.supplier_lot}
            for lot in db.scalars(stmt.order_by(Lot.id.desc()).limit(limit))]


@router.get("/by-code/{code:path}")
def by_code(code: str, user: User = Depends(any_of("lot.view", "lot.split", "temp.record")), db: Session = Depends(get_db)):
    """What a scanned or typed code refers to, and whether it may be used right now."""
    lot = db.scalar(select(Lot).where(Lot.code == lot_code(code)))
    if not lot:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No lot has that code")
    check_location(user, db, lot.location_id)
    now = timeutil.utc_now()
    return {**_lot(lot, _maps(db), now), "blocked": usable(lot, now)}


@router.get("/card/{code:path}")
def card(code: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """What a label's QR code shows anyone signed in, kitchen or outlet: the item, its dates and where it has been, and nothing from the lot system itself."""
    lot = db.scalar(select(Lot).where(Lot.code == lot_code(code)))
    if not lot:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No lot has that code")
    now, maps = timeutil.utc_now(), _maps(db)
    path = [*ancestors(db, lot.id), lot]  # oldest first, ending with this lot

    def step(x: Lot) -> dict:
        d = _lot(x, maps, now)
        return {"code": d["code"], "kind": d["kind"], "item": d["item"], "condition_label": d["condition_label"], "location": d["location"], "at": d["created_at"],
                "produced_on": d["produced_on"], "expiry_on": d["expiry_on"], "use_by": d["use_by"], "supplier": d["supplier"], "pack_description": d["pack_description"],
                "thawed_at": d["thawed_at"], "refrozen": d["refrozen"]}
    here = step(lot)
    return {**here, "group_label": GROUPS[lot.food_group][0], "origin": lot.origin, "status": lot.status, "past_use_by": bool(lot.use_by and lot.use_by < now),
            "pack_count": lot.pack_count, "blocked": usable(lot, now), "defrost_count": _defrost_count(db, lot), "journey": [step(x) for x in path]}


MAX_LABELS = 200
ORIGIN_REQUIRED = {"poultry", "red_meat"}  # the label must say where meat came from


def link_base(request: Request) -> str:
    """The site's web address for QR codes: the configured one, else the page the person is using (its Referer); empty leaves the QR as the plain code."""
    if settings.public_url.strip():
        return settings.public_url.strip().rstrip("/")
    parts = urlsplit(request.headers.get("referer") or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme in ("http", "https") and parts.netloc else ""


def lot_link(base: str, code: str) -> str:
    return f"{base}/l/{quote(code, safe='')}" if base else ""


def _get_for_label(db: Session, user: User, lot_id: int) -> Lot:
    """A lot the user may see, or one they issued to an outlet outside their own locations: its label has to be printed here and sent with the food."""
    try:
        return _get(db, user, lot_id)
    except HTTPException as exc:
        lot = db.get(Lot, lot_id)
        if exc.status_code == status.HTTP_403_FORBIDDEN and lot and lot.created_by == user.id and db.scalar(
                select(LotEvent.id).where(LotEvent.lot_id == lot.id, LotEvent.kind == "issue", LotEvent.user_id == user.id)):
            return lot
        raise


def label_pages(db: Session, user: User, lot_ids: list[int], copies: int, style: str = "container", base: str = "") -> list[dict]:
    """The label content for each lot, repeated per copy, for lots the user may see; a pack style prints one label per pack of a portion lot."""
    maps = _maps(db)
    pages = []
    for lot_id in lot_ids:
        lot = _get_for_label(db, user, lot_id)
        link = lot_link(base, lot.code)
        cycles = _defrost_count(db, lot) if lot.refrozen else 1
        again = db.execute(select(LotEvent.at, LotEvent.user_id).where(LotEvent.lot_id == lot.id, LotEvent.kind == "refreeze").order_by(LotEvent.id.desc()).limit(1)).first() if lot.refrozen and lot.condition == "frozen" else None
        packs = lot.pack_count or 1 if style == "pack" and lot.kind == "portion" else 0
        if len(pages) + max(packs, 1) * copies > MAX_LABELS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"At most {MAX_LABELS} labels at a time")
        if packs:
            # one label per pack, each numbered "Pack 3 of 10"; copies repeat each numbered label
            pages += [{**_label(lot, maps, style, again and tuple(again), cycles), "pack": f"Pack {n} of {packs}", "link": link, "date_box": lot.condition == "frozen"} for n in range(1, packs + 1) for _ in range(copies)]
        else:
            pages += [{**_label(lot, maps, style, again and tuple(again), cycles), "link": link, "date_box": lot.condition == "frozen"}] * copies
    if not int(get_setting(db, "labels.show_qr") or 0):  # printed without a QR code: the layout uses the space for larger text and a larger lot code
        pages = [{**page, "qr": False} for page in pages]
    return pages


@router.get("/labels")
def print_labels(ids: str = Query(max_length=600), copies: int = Query(1, ge=1, le=50), fmt: Literal["pdf", "zpl", "html"] = "pdf",
                 style: Literal["container", "pack"] = "container",
                 dpi: int = Query(203, ge=150, le=600), flip: bool = False, request: Request = None, layout: Literal["landscape", "portrait"] = "landscape", user: User = Depends(any_of("lot.view", "lot.receive", "lot.split")), db: Session = Depends(get_db)):
    """75 x 50 mm labels, one per copy, as a PDF to print or as ZPL for a Zebra printer."""
    try:
        wanted = [int(part) for part in ids.split(",") if part.strip()]
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "ids must be lot numbers separated by commas") from None
    if not wanted or len(wanted) > 100:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose between 1 and 100 lots")
    pages = label_pages(db, user, wanted, copies, style, link_base(request))
    if fmt == "zpl":
        return Response(labels.labels_zpl(pages, dpi, flip), media_type="text/plain", headers={"Content-Disposition": 'attachment; filename="lot-labels.zpl"'})
    if fmt == "html":
        return Response(labels.labels_html(pages, flip, layout), media_type="text/html", headers={"Content-Disposition": 'inline; filename="lot-labels.html"'})
    return Response(labels.labels_pdf(pages, flip), media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="lot-labels.pdf"'})


class CustomLabelIn(BaseModel):
    """A label typed by hand, for food that was not received as a lot: it prints at the same size, with no QR code and nothing recorded against a lot."""
    item: str = Field(min_length=2, max_length=120)
    detail: str | None = Field(default=None, max_length=120)
    storage: str | None = Field(default=None, max_length=60)  # for example "Keep chilled 0-5 C"
    made_at: datetime | None = None  # when it was made; none means now
    use_by: datetime | None = None
    chilled: bool = False  # chilled food: the label adds "Do not refreeze" by itself
    copies: int = Field(default=1, ge=1, le=50)

    @field_validator("item", "detail", "storage")
    @classmethod
    def _tidy(cls, value: str | None) -> str | None:
        return " ".join(value.split()) if value else None


MANUAL_LABEL_LOCKED = "A manager has locked the Manual label for butchers"


def _manual_label_locked(db: Session, user: User) -> bool:
    """The setting that locks the Manual label for butchers is on, and this person is one: they portion lots (butcher) but are not a manager."""
    have = permissions_of(user)
    return bool(get_setting(db, "lots.lock_manual_label_for_butchers")) and "lot.split" in have and "lot.manage" not in have


def check_manual_label(db: Session, user: User) -> None:
    if _manual_label_locked(db, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, MANUAL_LABEL_LOCKED)


@router.get("/manual-label-access")
def manual_label_access(user: User = Depends(any_of("lot.view", "lot.receive", "lot.split")), db: Session = Depends(get_db)):
    return {"locked": _manual_label_locked(db, user)}


def _default_tz(db: Session, user: User) -> str:
    allowed = scoped_locations(user, db)
    stmt = select(Location.timezone).order_by(Location.id).limit(1)
    if allowed is not None:
        stmt = select(Location.timezone).where(Location.id.in_(allowed)).order_by(Location.id).limit(1)
    return db.scalar(stmt) or "UTC"


@router.get("/shelf-life-preview")
def shelf_life_preview(food_group: Group, condition: Literal["chilled_raw", "vacuum_chilled", "frozen"], vacuum_packed: bool = False, made_at: datetime | None = None,
                       user: User = Depends(any_of("lot.view", "lot.receive", "lot.split")), db: Session = Depends(get_db)):
    """The use-by our shelf-life rule gives food of this group, kept this way, made at this time: what the manual label fills in by itself."""
    check_manual_label(db, user)
    start = _naive_utc(made_at) if made_at else timeutil.utc_now()
    vacuum_key = "frozen_vacuum" if condition == "frozen" else "vacuum_chilled"
    own = shelf_hours(db, food_group, vacuum_key) if vacuum_packed else None
    plain = "chilled_raw" if condition == "vacuum_chilled" else condition  # no vacuum rule set: the plain chilled or frozen rule is used, and the label form says so
    try:
        use_by = use_by_for(db, food_group, plain, start, None, _default_tz(db, user), rule_required=True, vacuum=vacuum_packed)
        if own is not None and condition != "frozen":
            use_by = use_by_for(db, food_group, "vacuum_chilled", start, None, _default_tz(db, user), rule_required=True)
    except LotError as exc:
        return {"use_by": None, "problem": str(exc), "vacuum_rule": own is not None}
    return {"use_by": iso(use_by), "problem": None, "vacuum_rule": own is not None}


def custom_pages(db: Session, user: User, body: CustomLabelIn) -> list[dict]:
    check_manual_label(db, user)
    tz = _default_tz(db, user)
    made = _naive_utc(body.made_at) if body.made_at else timeutil.utc_now()
    use_by = _naive_utc(body.use_by) if body.use_by else None
    if use_by is not None and use_by <= made:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The use-by must be after the time it was made")
    name = _maps(db)["user"].get(user.id)
    info = {"custom": True, "code": "MANUAL LABEL", "item": body.item, "detail": body.detail or "", "condition": "", "pack": body.storage or "", "warning": "Do not refreeze" if body.chilled else "", "stamp_label": "Made",
            "stamped": timeutil.local_text(made, tz), "by": _initials(name), "use_by": timeutil.local_text(use_by, tz) if use_by else ""}
    return [info] * body.copies


@router.get("/custom-labels")
def custom_labels(item: str = Query(min_length=2, max_length=120), detail: str | None = Query(None, max_length=120), storage: str | None = Query(None, max_length=60),
                  made_at: datetime | None = None, use_by: datetime | None = None, chilled: bool = False, copies: int = Query(1, ge=1, le=50), fmt: Literal["pdf", "zpl", "html"] = "pdf",
                  dpi: int = Query(203, ge=150, le=600), flip: bool = False, layout: Literal["landscape", "portrait"] = "landscape",
                  user: User = Depends(any_of("lot.view", "lot.receive", "lot.split")), db: Session = Depends(get_db)):
    """The same 75 x 50 mm label, typed by hand: for food that has no lot, so it links to nothing."""
    pages = custom_pages(db, user, CustomLabelIn(item=item, detail=detail, storage=storage, made_at=made_at, use_by=use_by, chilled=chilled, copies=copies))
    if fmt == "zpl":
        return Response(labels.labels_zpl(pages, dpi, flip), media_type="text/plain", headers={"Content-Disposition": 'attachment; filename="manual-labels.zpl"'})
    if fmt == "html":
        return Response(labels.labels_html(pages, flip, layout), media_type="text/html", headers={"Content-Disposition": 'inline; filename="manual-labels.html"'})
    return Response(labels.labels_pdf(pages, flip), media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="manual-labels.pdf"'})


@router.get("/today")
def today_summary(location_id: int | None = None, user: User = Depends(require("lot.view")), db: Session = Depends(get_db)):
    """Four counts for the Food Traceability start screen: what needs attention now. Counts only, nothing is changed."""
    now = timeutil.utc_now()
    base = _scoped(select(func.count()).select_from(Lot), user, db)
    if location_id is not None:
        check_location(user, db, location_id)
        base = base.where(Lot.location_id == location_id)
    done = _finished_sql()
    tzs = {t for (t,) in db.execute(select(Location.timezone).where(Location.id == location_id) if location_id is not None else select(Location.timezone).limit(1))}
    tz = next(iter(tzs), "UTC")
    midnight = timeutil.local_to_utc(timeutil.local_date(now, tz), time(0, 0), tz)
    one = lambda stmt: int(db.scalar(stmt) or 0)  # noqa: E731
    return {
        "expiring": one(base.where(Lot.status == "active", Lot.use_by.is_not(None), Lot.use_by <= now + timedelta(hours=48))),
        "on_hold": one(base.where(Lot.status == "on_hold")),
        "defrosting": one(base.where(Lot.status == "active", Lot.condition == "thawed", Lot.thawed_at.is_not(None), ~done)),
        "received_today": one(base.where(Lot.kind == "received", Lot.created_at >= midnight)),
    }


@router.get("/defrosting")
def defrosting_now(location_id: int | None = None, user: User = Depends(require("lot.view")), db: Session = Depends(get_db)):
    """Lots whose defrosting has started and is not recorded as finished: shown with how long they have been defrosting. Display only, nothing is overdue or alarmed."""
    now = timeutil.utc_now()
    stmt = _scoped(select(Lot), user, db).where(Lot.condition == "thawed", Lot.thawed_at.is_not(None), Lot.status == "active", ~_finished_sql()).order_by(Lot.thawed_at)
    if location_id is not None:
        stmt = stmt.where(Lot.location_id == location_id)
    lots = list(db.scalars(stmt.limit(100)))
    maps = _maps(db)
    limits: dict[int, dict] = {}
    items = [{"id": x.id, "code": x.code, "item": maps["item"].get(x.food_item_id), "location": maps["location"].get(x.location_id),
              "qty": float(x.qty) if x.qty is not None else None, "unit": x.unit, "started_at": iso(x.thawed_at),
              "minutes": max(0, int((now - x.thawed_at).total_seconds() // 60)),
              "max_hours": int(get_setting(db, "defrost.max_hours") or 0), "over_limit": _defrost_too_long(db, x, now),
              "limits": limits.setdefault(x.location_id, defrost_limits(db, x.location_id))} for x in lots]
    # time ins typed straight into the Defrosting log for food that is not a lot that is listed above: shown by name
    from ..services.monitoring import pending_entries
    allowed = scoped_locations(user, db)
    points = select(Equipment).where(Equipment.kind == "Defrosting", Equipment.active.is_(True))
    if allowed is not None:
        points = points.where(Equipment.location_id.in_(allowed))
    if location_id is not None:
        points = points.where(Equipment.location_id == location_id)
    listed = {x.id for x in lots}
    entries = []
    for e in pending_entries(db, list(db.scalars(points)), now):
        linked = set(db.scalars(select(ReadingLot.lot_id).where(ReadingLot.reading_id == e["start_reading_id"])))
        if linked & listed:
            continue
        entries.append({"start_reading_id": e["start_reading_id"], "item": e["item"], "equipment": e["equipment"], "started_at": e["started_at"], "minutes": e["minutes_open"]})
    return {"total": len(items) + len(entries), "items": items, "entries": entries}


@router.get("/defrosted")
def defrosted_lots(q: str | None = None, state: Literal["all", "progress", "finished"] = "all", location_id: int | None = None, page: int = 1, size: int = 25,
                   user: User = Depends(require("lot.view")), db: Session = Depends(get_db)):
    """Every lot that was defrosted, whole lots and parts taken out of a frozen lot together: when defrosting started, when it finished, and what it is now."""
    done = _finished_sql()
    stmt = _scoped(select(Lot).join(FoodItem, FoodItem.id == Lot.food_item_id), user, db).where(Lot.thawed_at.is_not(None))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Lot.code.ilike(like), FoodItem.name.ilike(like), Lot.supplier_lot.ilike(like)))
    if state == "progress":
        stmt = stmt.where(~done)
    elif state == "finished":
        stmt = stmt.where(done)
    if location_id is not None:
        check_location(user, db, location_id)
        stmt = stmt.where(Lot.location_id == location_id)
    total, rows = paginate(db, stmt.order_by(Lot.thawed_at.desc(), Lot.id.desc()), page, size)
    now = timeutil.utc_now()
    maps = _maps(db)
    lots = [r[0] for r in rows]
    ids = [x.id for x in lots]
    finish = {e.lot_id: e for e in db.scalars(select(LotEvent).where(LotEvent.lot_id.in_(ids), LotEvent.kind == "defrosted").order_by(LotEvent.at))} if ids else {}
    parents = dict(db.execute(select(LotLink.child_id, Lot.code).join(Lot, Lot.id == LotLink.parent_id).where(LotLink.child_id.in_(ids))).all()) if ids else {}
    cut: dict[int, list[str]] = {}
    for parent_id, code in db.execute(select(LotLink.parent_id, Lot.code).join(Lot, Lot.id == LotLink.child_id).where(LotLink.parent_id.in_(ids), Lot.kind == "portion").order_by(Lot.id)).all() if ids else []:
        cut.setdefault(parent_id, []).append(code)
    items = []
    for x in lots:
        end = finish.get(x.id)
        items.append({**_lot(x, maps, now), "finished_at": iso(end.at) if end else None, "finish_note": end.detail if end else None, "from_lot": parents.get(x.id),
                      "minutes": None if end else max(0, int((now - x.thawed_at).total_seconds() // 60)), "portions": cut.get(x.id, []),
                      "over_limit": _defrost_too_long(db, x, end.at if end else now)})
    return {"total": total, "items": items}


def _defrost_row(x: Lot, maps: dict, now: datetime) -> dict:
    return {"id": x.id, "code": x.code, "item": maps["item"].get(x.food_item_id), "location": maps["location"].get(x.location_id), "pack": x.pack_description, "packs": x.pack_count,
            "qty": float(x.qty) if x.qty is not None else None, "unit": x.unit, "use_by": iso(x.use_by), "past_use_by": bool(x.use_by and x.use_by < now), "supplier_lot": x.supplier_lot,
            "started_at": iso(x.thawed_at)}


@router.get("/defrostable")
def defrostable(q: str | None = None, location_id: int | None = None, user: User = Depends(any_of("lot.view", "lot.split", "temp.record")), db: Session = Depends(get_db)):
    """What can go into the Defrosting log: frozen lots to choose from, and (greyed, with their time in) lots that are already defrosting, so one is never put in twice. A typed text narrows both."""
    now, maps = timeutil.utc_now(), _maps(db)
    base = _scoped(select(Lot).join(FoodItem, FoodItem.id == Lot.food_item_id).where(Lot.status == "active"), user, db)
    if location_id is not None:
        base = base.where(Lot.location_id == location_id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        base = base.where(or_(Lot.code.ilike(like), FoodItem.name.ilike(like), Lot.supplier_lot.ilike(like), Lot.pack_description.ilike(like)))
    frozen = [{**_defrost_row(x, maps, now), "blocked": usable(x, now)} for x in db.scalars(base.where(Lot.condition == "frozen").order_by(Lot.id.desc()).limit(30))]
    going = [_defrost_row(x, maps, now) for x in db.scalars(base.where(Lot.condition == "thawed", Lot.thawed_at.is_not(None), ~_finished_sql()).order_by(Lot.thawed_at).limit(10))]
    return {"frozen": frozen, "defrosting": going}


def _clock(db: Session, lot: Lot, when: datetime) -> str:
    return timeutil.local_text(when, db.get(Location, lot.location_id).timezone)


@router.get("/{lot_id}/recent")
def recent_activity(lot_id: int, minutes: int = Query(15, ge=1, le=240), user: User = Depends(any_of("lot.view", "lot.split", "temp.record")), db: Session = Depends(get_db)):
    """What was done to this lot a moment ago, so a second save of the same defrost or the same cut can be questioned before it is made."""
    lot = _get(db, user, lot_id)
    since, names = timeutil.utc_now() - timedelta(minutes=minutes), _maps(db)["user"]
    out = []
    for e in db.scalars(select(LotEvent).where(LotEvent.lot_id == lot.id, LotEvent.kind == "thaw", LotEvent.at >= since).order_by(LotEvent.at)):
        out.append({"kind": "defrost", "code": lot.code, "at": iso(e.at), "when": _clock(db, lot, e.at), "by": names.get(e.user_id), "detail": e.detail})
    for child in db.scalars(select(Lot).join(LotLink, LotLink.child_id == Lot.id).where(LotLink.parent_id == lot.id, Lot.kind == "portion", Lot.created_at >= since).order_by(Lot.id)):
        out.append({"kind": "cut", "code": child.code, "at": iso(child.created_at), "when": _clock(db, lot, child.created_at), "by": names.get(child.created_by),
                    "detail": child.pack_description, "packs": child.pack_count, "qty": float(child.qty) if child.qty is not None else None, "unit": child.unit})
    return out


def _unlinked_defrosts(db: Session, user: User, location_id: int | None, days: int) -> list[TemperatureReading]:
    since = timeutil.utc_now() - timedelta(days=days)
    stmt = select(TemperatureReading).join(Equipment, Equipment.id == TemperatureReading.equipment_id).join(EquipmentSchedule, EquipmentSchedule.id == TemperatureReading.schedule_id).where(
        Equipment.kind == "Defrosting", EquipmentSchedule.phase == "start", TemperatureReading.rejected_at.is_(None), TemperatureReading.recorded_at >= since,
        TemperatureReading.cooked_from_id.is_(None), TemperatureReading.reference.is_not(None),
        ~select(ReadingLot.reading_id).where(ReadingLot.reading_id == TemperatureReading.id).exists())
    allowed = scoped_locations(user, db)
    if allowed is not None:
        stmt = stmt.where(TemperatureReading.location_id.in_(allowed))
    if location_id is not None:
        stmt = stmt.where(TemperatureReading.location_id == location_id)
    return list(db.scalars(stmt.order_by(TemperatureReading.recorded_at.desc()).limit(100)))


@router.get("/unlinked-defrosts")
def unlinked_defrosts(location_id: int | None = None, days: int = Query(30, ge=1, le=120), user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    """Time ins typed into the Defrosting log by name, with no lot: each with the lot that most likely is it (same place, defrosting started within a couple of hours, name in common)."""
    names, maps, out = _maps(db)["user"], _maps(db), []
    for r in _unlinked_defrosts(db, user, location_id, days):
        words = [w for w in (r.reference or "").lower().replace(",", " ").split() if len(w) >= 3]
        near = db.scalars(select(Lot).where(Lot.location_id == r.location_id, Lot.thawed_at.is_not(None), Lot.thawed_at >= r.recorded_at - timedelta(hours=2), Lot.thawed_at <= r.recorded_at + timedelta(hours=2)).order_by(Lot.thawed_at))
        best = next((x for x in near if any(w in (maps["item"].get(x.food_item_id) or "").lower() or w in x.code.lower() for w in words)), None)
        out.append({"reading_id": r.id, "reference": r.reference, "comment": r.comment, "at": iso(r.recorded_at), "by": names.get(r.recorded_by), "point": db.get(Equipment, r.equipment_id).name,
                    "location_id": r.location_id, "match": {"id": best.id, "code": best.code, "item": maps["item"].get(best.food_item_id), "started_at": iso(best.thawed_at)} if best else None})
    return out


class LinkIn(BaseModel):
    lot_id: int


@router.post("/unlinked-defrosts/{reading_id}/link")
def link_defrost(reading_id: int, body: LinkIn, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    """A manager joins a name-only Defrosting entry to the lot it really was. Nothing about the lot changes; the entry now shows under it and stops appearing as a separate defrost."""
    reading = next((r for r in _unlinked_defrosts(db, user, None, 120) if r.id == reading_id), None)
    if not reading:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That entry is not waiting to be linked")
    lot = _get(db, user, body.lot_id)
    if lot.location_id != reading.location_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That lot is at a different place")
    db.add(ReadingLot(reading_id=reading.id, lot_id=lot.id))
    db.add(LotEvent(lot_id=lot.id, kind="edit", detail=f"Defrosting log entry \"{(reading.reference or '')[:60]}\" linked to this lot"[:300], user_id=user.id, at=timeutil.utc_now()))
    audit(db, user, "lot.link_defrost_entry", "lot", lot.id, None, {"reading_id": reading.id, "reference": reading.reference})
    db.commit()
    return {"linked": True, "lot": lot.code}


@router.get("")
def list_lots(q: str | None = None, lot_status: str | None = Query(None, alias="status"), food_group: str | None = None,
              location_id: int | None = None, supplier_id: int | None = None, expiring_hours: int | None = Query(None, ge=1, le=8760), page: int = 1,
              size: int = 25, grouped: bool = False, kind: Literal["received", "portion"] | None = None,
              storage: Literal["chilled", "frozen", "thawed"] | None = None, user: User = Depends(require("lot.view")), db: Session = Depends(get_db)):
    stmt = _scoped(select(Lot).join(FoodItem, FoodItem.id == Lot.food_item_id), user, db)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Lot.code.ilike(like), FoodItem.name.ilike(like), Lot.supplier_lot.ilike(like), Lot.pack_description.ilike(like)))
    if lot_status == "live":  # still in the kitchen: usable, or held for a manager to decide
        stmt = stmt.where(Lot.status.in_(("active", "on_hold")))
    elif lot_status == "history":  # finished with: used up or discarded
        stmt = stmt.where(Lot.status.in_(("used_up", "discarded")))
    elif lot_status in STATUSES:
        stmt = stmt.where(Lot.status == lot_status)
    if food_group in GROUPS:
        stmt = stmt.where(Lot.food_group == food_group)
    if supplier_id is not None:
        stmt = stmt.where(Lot.supplier_id == supplier_id)
    if location_id is not None:
        check_location(user, db, location_id)
        stmt = stmt.where(Lot.location_id == location_id)
    now = timeutil.utc_now()
    if expiring_hours:
        stmt = stmt.where(Lot.status == "active", Lot.use_by.is_not(None), Lot.use_by <= now + timedelta(hours=expiring_hours))
    if kind:
        stmt = stmt.where(Lot.kind == kind)
    if storage:  # chilled covers raw and vacuum-packed chilled food
        stmt = stmt.where(Lot.condition.in_(("chilled_raw", "vacuum_chilled") if storage == "chilled" else (storage,)))
    if grouped:
        return _families(db, user, stmt, page, size, now)
    total, rows = paginate(db, stmt.order_by(Lot.id.desc()), page, size)
    maps = _maps(db)
    items = [_lot(r[0], maps, now) for r in rows]
    ids = [r[0].id for r in rows]
    if ids:  # what a lot was cut from (its parent's code) and, for a lot with portions cut from it, what is in them and what is left
        parent = aliased(Lot)
        from_codes: dict[int, list[str]] = {}
        for child_id, code in db.execute(select(LotLink.child_id, parent.code).join(parent, parent.id == LotLink.parent_id).where(LotLink.child_id.in_(ids)).order_by(parent.id)):
            from_codes.setdefault(child_id, []).append(code)
        has_parts = set(db.scalars(select(LotLink.parent_id).where(LotLink.parent_id.in_(ids)).distinct()))
        for item, row in zip(items, rows):
            item["from_codes"] = from_codes.get(row[0].id, [])
            if kind != "received":
                item["balance"] = balance(db, row[0]) if row[0].id in has_parts else None
    if kind == "received":
        made = dict(db.execute(select(LotLink.parent_id, func.count()).where(LotLink.parent_id.in_(ids)).group_by(LotLink.parent_id)).all()) if ids else {}
        parts = dict(db.execute(select(LotLink.parent_id, func.count()).join(Lot, Lot.id == LotLink.child_id).where(
            LotLink.parent_id.in_(ids), Lot.thawed_at.is_not(None)).group_by(LotLink.parent_id)).all()) if ids else {}
        for item, row in zip(items, rows):
            item["portion_count"] = made.get(row[0].id, 0)  # lots made from it
            item["defrosted_parts"] = parts.get(row[0].id, 0)  # of those, how many were defrosted (a part taken out of a frozen lot)
            item["balance"] = balance(db, row[0]) if made.get(row[0].id) else None
    return {"total": total, "items": items}


def _families(db: Session, user: User, matching, page: int, size: int, now: datetime) -> dict:
    """The delivery each matching lot came from, newest first, with every lot made from it nested beneath and what is left to portion."""
    parents_of: dict[int, list[int]] = {}
    made_from: dict[int, list[int]] = {}
    for parent_id, child_id in db.execute(select(LotLink.parent_id, LotLink.child_id)):
        parents_of.setdefault(child_id, []).append(parent_id)
        made_from.setdefault(parent_id, []).append(child_id)

    def tops(lot_id: int) -> set[int]:
        """The deliveries a lot came from: more than one for a mix, which is then listed under each of them."""
        found, seen, stack = set(), {lot_id}, [lot_id]
        while stack:
            current = stack.pop()
            above = [p for p in parents_of.get(current, []) if p not in seen]
            if not parents_of.get(current):
                found.add(current)
            seen.update(above)
            stack += above
        return found

    roots: set[int] = set()
    for lot_id in db.scalars(matching.with_only_columns(Lot.id)):
        roots |= tops(lot_id)
    visible = set(db.scalars(_scoped(select(Lot.id).where(Lot.id.in_(roots)), user, db))) if roots else set()
    ordered = sorted(visible, reverse=True)
    page_roots = ordered[(page - 1) * size: page * size]
    wanted, stack = set(), list(page_roots)
    while stack:
        lot_id = stack.pop()
        if lot_id not in wanted:
            wanted.add(lot_id)
            stack += made_from.get(lot_id, [])
    lots = {lot.id: lot for lot in db.scalars(select(Lot).where(Lot.id.in_(wanted)))} if wanted else {}
    maps = _maps(db)
    mix_ids = {p for lot_id in wanted for p in parents_of.get(lot_id, []) if len(parents_of[lot_id]) > 1}
    mix_codes = dict(db.execute(select(Lot.id, Lot.code).where(Lot.id.in_(mix_ids))).all()) if mix_ids else {}

    def node(lot_id: int) -> dict:
        kids = sorted(c for c in made_from.get(lot_id, []) if c in lots)
        mixed = [mix_codes[p] for p in sorted(parents_of[lot_id])] if lot_id in parents_of and len(parents_of[lot_id]) > 1 else None
        return {**_lot(lots[lot_id], maps, now), "children": [node(c) for c in kids], "balance": balance(db, lots[lot_id]) if kids else None, "mixed_from": mixed}

    return {"total": len(ordered), "items": [node(i) for i in page_roots if i in lots]}


@router.post("", status_code=201)
def receive_lot(body: ReceiveIn, user: User = Depends(require("lot.receive")), db: Session = Depends(get_db)):
    """A delivery line becomes a lot with its own code, the supplier's details and a use-by date."""
    check_location(user, db, body.location_id)
    item = db.get(FoodItem, body.food_item_id)
    if not item or not item.active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a food item from the list")
    if not db.get(Supplier, body.supplier_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown supplier")
    if item.food_group in ORIGIN_REQUIRED and not _clean(body.origin):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Enter where the {GROUPS[item.food_group][0].lower()} comes from (its country of origin)")
    tz = db.get(Location, body.location_id).timezone
    now = timeutil.utc_now()
    arrived = _received_moment(body.received_at, now)
    _check_produced(body.produced_on, arrived, tz)
    use_by = received_use_by(db, item.food_group, body.condition, arrived, body.expiry_on, tz)
    if use_by is not None and use_by <= now:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This food is already past its expiry date. Reject the delivery instead of receiving it")
    limit = cold_chain_limits(db)[body.condition]
    too_warm = body.temp_c is not None and body.temp_c > Decimal(str(limit))
    lot = Lot(code=received_code(db, body.supplier_lot), kind="received", food_item_id=item.id, food_group=item.food_group,
              condition=body.condition, supplier_id=body.supplier_id, supplier_lot=_clean(body.supplier_lot), produced_on=body.produced_on,
              expiry_on=body.expiry_on, use_by=use_by, temp_c=body.temp_c, qty=body.qty, unit=_clean(body.unit), pack_count=body.pack_count,
              tag_number=_clean(body.tag_number), origin=_clean(body.origin), location_id=body.location_id, note=_clean(body.note), created_by=user.id, created_at=arrived)
    if too_warm:
        lot.status = "on_hold"
    db.add(lot)
    db.flush()
    if too_warm:
        db.add(LotEvent(lot_id=lot.id, kind="status", detail=f"Held on arrival: {body.temp_c:g} C is above the {limit:g} C limit for {CONDITIONS[body.condition].lower()} food",
                        user_id=user.id, at=now))
    audit(db, user, "lot.receive", "lot", lot.id, None, {"code": lot.code, "item": item.name, "supplier_lot": lot.supplier_lot})
    db.commit()
    return _lot(lot, _maps(db), now)


RECEIVED_BACK_DAYS = 30


def _received_moment(value: datetime | None, now: datetime) -> datetime:
    """The time a delivery arrived: now unless an earlier time was entered; never in the future or more than a month back."""
    if value is None:
        return now
    at = _naive_utc(value)
    if at > now + timedelta(minutes=2):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The received time cannot be in the future")
    if at < now - timedelta(days=RECEIVED_BACK_DAYS):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The received time cannot be more than {RECEIVED_BACK_DAYS} days ago")
    return min(at, now)


def _check_produced(produced: date | None, arrived: datetime, tz: str) -> None:
    """Food cannot have been produced after the day it was received."""
    if produced and produced > timeutil.local_date(arrived, tz):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The production date ({produced.strftime('%d %b %Y')}) cannot be after the day it was received ({timeutil.local_date(arrived, tz).strftime('%d %b %Y')})")


EDITABLE = ("food_item_id", "condition", "supplier_id", "supplier_lot", "produced_on", "expiry_on", "temp_c", "qty", "unit", "pack_count", "tag_number", "origin", "note")


DELIVERY_LOCKED = "A manager has locked received deliveries for butchers, so only a manager can correct this delivery"


def _delivery_locked(db: Session, user: User) -> bool:
    """The setting that locks received deliveries for butchers is on, and this person is one: they portion lots (butcher) but are not a manager."""
    have = permissions_of(user)
    return bool(get_setting(db, "lots.lock_delivery_for_butchers")) and "lot.split" in have and "lot.manage" not in have


@router.put("/{lot_id}")
def edit_lot(lot_id: int, body: EditIn, user: User = Depends(any_of("lot.receive", "lot.manage")), db: Session = Depends(get_db)):
    """Corrects a delivery that was entered wrongly, until it is portioned or used in a check. A changed supplier lot number renumbers the lot, so its label is reprinted."""
    lot = _get(db, user, lot_id)
    if _delivery_locked(db, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, DELIVERY_LOCKED)
    blocked = edit_block(db, lot)
    if blocked:
        raise HTTPException(status.HTTP_409_CONFLICT, blocked)
    item = db.get(FoodItem, body.food_item_id)
    if not item or (not item.active and item.id != lot.food_item_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a food item from the list")
    if not db.get(Supplier, body.supplier_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown supplier")
    if item.food_group in ORIGIN_REQUIRED and not _clean(body.origin):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Enter where the {GROUPS[item.food_group][0].lower()} comes from (its country of origin)")
    tz = db.get(Location, lot.location_id).timezone
    now = timeutil.utc_now()
    arrived = lot.created_at
    date_changed = False
    if body.received_at is not None:
        wanted = _naive_utc(body.received_at)
        if abs((wanted - lot.created_at).total_seconds()) >= 60:  # a different time than the one on the lot
            if "lot.manage" not in permissions_of(user):
                raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a manager can change the received date")
            arrived, date_changed = _received_moment(body.received_at, now), True
            if lot.thawed_at and lot.thawed_at < arrived:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "The lot was defrosted before that time, so it cannot have been received then")
    _check_produced(body.produced_on, arrived, tz)
    use_by = received_use_by(db, item.food_group, body.condition, arrived, body.expiry_on, tz)
    if use_by is not None and use_by <= now:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This food is already past its expiry date, so the lot cannot be kept")
    new = {"food_item_id": body.food_item_id, "condition": body.condition, "supplier_id": body.supplier_id, "supplier_lot": _clean(body.supplier_lot),
           "produced_on": body.produced_on, "expiry_on": body.expiry_on, "temp_c": body.temp_c, "qty": body.qty, "unit": _clean(body.unit),
           "pack_count": body.pack_count, "tag_number": _clean(body.tag_number), "origin": _clean(body.origin), "note": _clean(body.note)}
    before = {k: getattr(lot, k) for k in EDITABLE}
    changed = [k for k in EDITABLE if before[k] != new[k]]
    old_code = lot.code
    was_received = lot.created_at
    for key in changed:
        setattr(lot, key, new[key])
    if date_changed:
        lot.created_at = arrived
    lot.food_group, lot.use_by = item.food_group, use_by
    if "supplier_lot" in changed and lot_code(new["supplier_lot"]) != lot_code(before["supplier_lot"] or ""):
        lot.code = received_code(db, new["supplier_lot"])
    limit = cold_chain_limits(db)[body.condition]
    too_warm = body.temp_c is not None and body.temp_c > Decimal(str(limit))
    held = too_warm and lot.status == "active"
    if held:
        lot.status = "on_hold"
    names = {"food_item_id": "food item", "supplier_id": "supplier", "supplier_lot": "supplier lot", "produced_on": "production date", "expiry_on": "expiry date",
             "temp_c": "temperature", "qty": "quantity", "pack_count": "pack count", "tag_number": "tag number"}
    said = ", ".join([names.get(k, k) for k in changed] + (["received date"] if date_changed else [])) or "nothing changed"
    detail = f"Corrected ({said}): {_clean(body.reason)}" + (f". Received date changed from {timeutil.local_text(was_received, tz)} to {timeutil.local_text(arrived, tz)}" if date_changed else "") + (f". Code changed from {old_code} to {lot.code}" if lot.code != old_code else "")
    db.add(LotEvent(lot_id=lot.id, kind="edit", detail=detail[:300], user_id=user.id, at=now))
    if held:
        db.add(LotEvent(lot_id=lot.id, kind="status", detail=f"Held after correction: {body.temp_c:g} C is above the {limit:g} C limit for {CONDITIONS[body.condition].lower()} food"[:300],
                        user_id=user.id, at=now))
    audit(db, user, "lot.edit", "lot", lot.id, {**{k: str(before[k]) if before[k] is not None else None for k in changed}, **({"received_at": iso(was_received)} if date_changed else {})},
          {**{k: str(new[k]) if new[k] is not None else None for k in changed}, **({"received_at": iso(arrived)} if date_changed else {}), "reason": body.reason})
    db.commit()
    return _lot(lot, _maps(db), now)


class PortionEditIn(BaseModel):
    condition: Literal["chilled_raw", "vacuum_chilled", "frozen", "thawed"]
    qty: Decimal | None = Field(default=None, ge=0, le=1000000)
    unit: str | None = Field(default=None, max_length=20)
    pack_count: int | None = Field(default=None, ge=1, le=10000)
    note: str | None = Field(default=None, max_length=500)
    reason: str = Field(min_length=3, max_length=200)
    vacuum_packed: bool = False
    marinated: bool | None = None  # none keeps what the portion has
    defrost_method: Literal["chiller", "cold_water", "microwave", "other"] | None = None  # late entry: how it was defrosted
    defrost_method_other: str | None = Field(default=None, max_length=30)
    produced_on: date | None = None  # dates: none means unchanged
    expiry_on: date | None = None
    use_by: datetime | None = None  # set by hand; otherwise worked out from the shelf life
    thawed_at: datetime | None = None  # late entry: when the portion was really thawed, if that was never recorded before it was cut
    thaw_temp_c: Decimal | None = Field(default=None, ge=-60, le=80)  # its temperature then, if known
    defrost_finished_at: datetime | None = None  # when defrosting finished, if known
    defrost_core_temp_c: Decimal | None = Field(default=None, ge=-60, le=80)


def portion_edit_block(db: Session, lot: Lot) -> str | None:
    """Why a portion lot can no longer be corrected, or None while it still may: it stops once it is used up, discarded or cut into further portions."""
    if lot.kind != "portion":
        return "Only a portion lot can be corrected here"
    if parent_count(db, lot.id) > 1:
        return "This lot is a mix of several lots. To change it, undo the mix and make it again"
    if lot.status not in ("active", "on_hold"):
        return f"This lot is {lot.status.replace('_', ' ')}, so it can no longer be corrected"
    if db.scalar(select(func.count()).select_from(LotLink).where(LotLink.parent_id == lot.id)):
        return "This portion has already been cut into further portions, so it can no longer be corrected"
    return None


@router.put("/{lot_id}/portion")
def edit_portion(lot_id: int, body: PortionEditIn, user: User = Depends(any_of("lot.manage", "lot.split")), db: Session = Depends(get_db)):
    """A manager or a butcher corrects a portion lot (for example a storage condition chosen by mistake): the use-by is worked out again from the shelf-life rule and never goes past its parent's."""
    lot = _get(db, user, lot_id)
    blocked = portion_edit_block(db, lot)
    if blocked:
        raise HTTPException(status.HTTP_409_CONFLICT, blocked)
    parent = db.scalar(select(Lot).join(LotLink, LotLink.parent_id == Lot.id).where(LotLink.child_id == lot.id))
    if parent and parent.condition == "thawed" and body.condition not in ("thawed", "frozen"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Defrosted food cannot be kept chilled again; it stays defrosted, or is frozen and flagged as possibly refrozen")
    if parent and parent.condition == "frozen" and body.condition not in ("frozen", "thawed"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{parent.code} is frozen and has no defrosting record, so this portion cannot be chilled. Record the defrosting time in and time out on {parent.code} first")
    late = None
    if body.condition == "thawed" and not (parent and parent.condition == "thawed") and lot.condition != "thawed":
        if body.thawed_at is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Only portions of a defrosted lot can be defrosted. Defrost the lot first, or enter when this portion was defrosted")
        late = _naive_utc(body.thawed_at)
        if late > timeutil.utc_now():
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "The defrost time cannot be in the future")
        if parent and late < parent.created_at:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "The defrost time cannot be before the lot was received")
        if body.defrost_finished_at is not None:
            if body.defrost_core_temp_c is None:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Enter the core temperature for the time out")
            if not late <= _naive_utc(body.defrost_finished_at) <= timeutil.utc_now() + timedelta(minutes=2):
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "The time out must be after the time in and not in the future")
    if lot.condition == "thawed" and body.condition != "thawed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Defrosted food cannot be frozen or re-stored")
    tz = db.get(Location, lot.location_id).timezone
    now = timeutil.utc_now()
    expiry = body.expiry_on or lot.expiry_on
    produced = body.produced_on or lot.produced_on
    if produced and expiry and expiry < produced:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The expiry date cannot be before the production date")
    freezing = body.condition == "frozen" and bool(parent and parent.condition in ("chilled_raw", "vacuum_chilled"))  # chilled food frozen in-house: the in-house frozen shelf life, not the supplier's chilled date
    try:
        marinated = lot.marinated if body.marinated is None else body.marinated
        use_by = use_by_for(db, lot.food_group, body.condition, late or lot.created_at, None if freezing else expiry, tz, rule_required=True, vacuum=body.vacuum_packed, marinated=marinated)
    except LotError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    if parent and parent.use_by and (use_by is None or parent.use_by < use_by) and not freezing:
        use_by = parent.use_by
    by_hand = body.use_by is not None
    if by_hand:  # the date is set by hand: it may shorten it, never reach past the supplier's date or the parent's use-by
        use_by_hand = _naive_utc(body.use_by)
        candidates = [use_by] if freezing else [x for x in (parent.use_by if parent else None, expiry_end(expiry, tz) if expiry else None) if x]  # frozen from chilled: the frozen shelf life is the ceiling
        ceiling = min(candidates) if candidates else None
        if ceiling is not None and use_by_hand > ceiling:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The use-by cannot be later than {timeutil.local_text(ceiling, tz)}, the earlier of the supplier's date and the lot it was cut from")
        use_by = use_by_hand
    if use_by is not None and use_by <= now:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The portion would already be past its use-by date" if by_hand else "With that storage the portion would already be past its use-by date")
    new = {"condition": body.condition, "qty": body.qty, "unit": _clean(body.unit), "pack_count": body.pack_count, "note": _clean(body.note), "produced_on": produced, "expiry_on": expiry}
    before = {k: getattr(lot, k) for k in new}
    changed = [k for k in new if before[k] != new[k]]
    was_use_by = lot.use_by
    for key in changed:
        setattr(lot, key, new[key])
    lot.use_by = use_by
    lot.refrozen = body.condition == "frozen" and bool(parent and parent.condition in ("frozen", "thawed"))
    lot.vacuum_packed = body.condition == "frozen" and body.vacuum_packed
    lot.marinated = marinated
    notes: list[str] = []
    if late:
        lot.thawed_at, lot.thawed_by = late, user.id
        lot.defrost_method = defrost_method_text(body.defrost_method, body.defrost_method_other)
        db.flush()
        db.add(LotEvent(lot_id=lot.id, kind="thaw", detail=f"Late entry: defrosted at {timeutil.local_text(late, tz)} before it was portioned, entered later; use by {timeutil.local_text(use_by, tz)}"[:300], user_id=user.id, at=late))
        notes.append(_log_defrost(db, user, lot, "start", body.thaw_temp_c, "Late entry: defrosting missed when the lot was cut", at=late)["note"])
        if body.defrost_finished_at is not None:
            done = _finish(db, user, lot, True, body.defrost_core_temp_c, _naive_utc(body.defrost_finished_at), now)
            notes += [*done["warnings"], *([done["monitoring"]["note"]] if done["monitoring"] else [])]
    names = {"condition": "storage", "qty": "quantity", "pack_count": "pack count", "produced_on": "production date", "expiry_on": "expiry date"}
    said = ", ".join([names.get(k, k) for k in changed] + (["use-by set by hand"] if by_hand else [])) or "nothing changed"
    db.add(LotEvent(lot_id=lot.id, kind="edit", detail=f"Corrected ({said}): {_clean(body.reason)}; use by {timeutil.local_text(use_by, tz)}"[:300], user_id=user.id, at=now))
    audit(db, user, "lot.edit_portion", "lot", lot.id, {**{k: str(before[k]) if before[k] is not None else None for k in changed}, "use_by": iso(was_use_by)},
          {**{k: str(new[k]) if new[k] is not None else None for k in changed}, "use_by": iso(use_by), "reason": body.reason})
    db.commit()
    return {**_lot(lot, _maps(db), now), "notes": notes}


@router.post("/{lot_id}/open-pack")
def open_vacuum_pack(lot_id: int, user: User = Depends(require("lot.split")), db: Session = Depends(get_db)):
    """The vacuum seal is broken: from now the open-product limit applies, never later than the use-by it already had."""
    lot = _get(db, user, lot_id)
    now = timeutil.utc_now()
    reason = usable(lot, now)
    if reason:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{reason}, so its pack cannot be opened here")
    if lot.condition != "vacuum_chilled":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a chilled vacuum-packed lot has a seal to open")
    hours = shelf_hours(db, lot.food_group, "chilled_raw")
    if hours is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"No open-product shelf-life rule for {GROUPS[lot.food_group][0]} (Chilled, raw). A manager sets it under Food Traceability > Shelf life")
    tz = db.get(Location, lot.location_id).timezone
    was = lot.use_by
    use_by = now + timedelta(hours=hours)
    if was and was < use_by:
        use_by = was
    lot.condition, lot.use_by = "chilled_raw", use_by
    db.add(LotEvent(lot_id=lot.id, kind="edit", detail=f"Vacuum pack opened: the open-product limit applies, use by {timeutil.local_text(use_by, tz)}"[:300], user_id=user.id, at=now))
    audit(db, user, "lot.open_pack", "lot", lot.id, {"condition": "vacuum_chilled", "use_by": iso(was)}, {"condition": "chilled_raw", "use_by": iso(use_by)})
    db.commit()
    return _lot(lot, _maps(db), now)


def _naive_utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(tzinfo=None) if moment.tzinfo else moment


@router.get("/{lot_id}/use-by-preview")
def use_by_preview(lot_id: int, condition: Literal["chilled_raw", "vacuum_chilled", "frozen", "thawed"], vacuum_packed: bool = False, marinated: bool = False,
                   user: User = Depends(require("lot.split")), db: Session = Depends(get_db)):
    """The use-by a portion cut from this lot now would get, and what limits it, so the Split form can show it before anything is saved. Nothing is changed."""
    parent = _get(db, user, lot_id)
    now = timeutil.utc_now()
    tz = db.get(Location, parent.location_id).timezone
    freezing = condition == "frozen" and parent.condition in ("chilled_raw", "vacuum_chilled", "thawed")  # frozen in-house, also after defrosting: the frozen shelf life counts from now
    try:
        use_by = use_by_for(db, parent.food_group, condition, now, None if freezing else parent.expiry_on, tz, rule_required=True, vacuum=vacuum_packed and condition == "frozen", marinated=marinated)
    except LotError as exc:
        return {"use_by": None, "limited_by": None, "problem": str(exc)}
    limited_by = None
    if parent.use_by and (use_by is None or parent.use_by < use_by) and not freezing:
        use_by, limited_by = parent.use_by, "lot"
    elif use_by and parent.expiry_on and not freezing and use_by == expiry_end(parent.expiry_on, tz):
        limited_by = "supplier"
    return {"use_by": iso(use_by), "limited_by": limited_by, "supplier_date": parent.expiry_on.isoformat() if parent.expiry_on else None, "problem": None}


@router.post("/{lot_id}/split", status_code=201)
def split_lot(lot_id: int, body: SplitIn, user: User = Depends(require("lot.split")), db: Session = Depends(get_db)):
    """Opening a lot into portion lots: each keeps the parent's supplier and dates, gets its own code and a use-by from the shelf-life rule."""
    parent = _get(db, user, lot_id)
    now = timeutil.utc_now()
    reason = usable(parent, now)
    late_defrost = bool(reason) and parent.condition == "thawed" and parent.status == "active" and bool(parent.use_by and parent.use_by < now)  # the defrosted use-by has passed: it may still be portioned to be frozen again, and that is flagged
    if late_defrost and _never_finished(db, parent, now):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{reason}. {NEVER_FINISHED}")
    defrost_use_by = timeutil.local_text(parent.use_by, db.get(Location, parent.location_id).timezone) if late_defrost else ""
    if reason and not late_defrost:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{reason}, so it cannot be split")
    tz = db.get(Location, parent.location_id).timezone
    manager = "lot.manage" in permissions_of(user)
    limits = cold_chain_limits(db)
    made = []
    held = []  # (child, why): portions cut too warm or after too long out of refrigeration are kept apart
    for part in body.parts:
        if part.keep_supplier_date:
            raise HTTPException(status.HTTP_409_CONFLICT, "Cutting a portion opens the pack, so the in-house limit applies, never later than the supplier's date. The supplier's date cannot be kept for a portion")
        if parent.condition == "frozen":
            raise HTTPException(status.HTTP_409_CONFLICT, "This lot is frozen. Defrost it first: record the defrosting time in and time out (open the lot and press Defrost this lot), then portion it")
        if late_defrost and part.condition != "frozen":
            raise HTTPException(status.HTTP_409_CONFLICT, f"The defrosted use-by ({defrost_use_by}) has already passed, so the portions can only be frozen again. They are then flagged as refrozen")
        if parent.condition == "thawed" and part.condition not in ("thawed", "frozen"):
            raise HTTPException(status.HTTP_409_CONFLICT, "Defrosted food cannot be kept chilled again; portion it as defrosted, or freeze it (it is then flagged as possibly refrozen)")
        if part.condition == "thawed" and parent.condition != "thawed":
            raise HTTPException(status.HTTP_409_CONFLICT, "Defrost the lot first, then portion it")
        # chilled food frozen in-house starts again on the in-house frozen shelf life: the supplier's chilled date no longer limits it 
        freezing = part.condition == "frozen" and parent.condition in ("chilled_raw", "vacuum_chilled", "thawed")
        try:
            use_by = use_by_for(db, parent.food_group, part.condition, now, None if freezing else parent.expiry_on, tz, rule_required=True, vacuum=part.vacuum_packed, marinated=part.marinated)
        except LotError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
        if parent.use_by and (use_by is None or parent.use_by < use_by) and not freezing:
            use_by = parent.use_by
        if part.use_by:
            chosen = _naive_utc(part.use_by)
            if chosen < now:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "The use-by date is already past")
            if use_by is not None and chosen > use_by and not manager:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a manager can set a use-by later than the shelf-life rule allows")
            caps = [use_by] if freezing else [x for x in (parent.use_by, expiry_end(parent.expiry_on, tz) if parent.expiry_on else None) if x]  # even a manager cannot pass the supplier's date or the lot it is cut from
            ceiling = min(caps) if caps else None
            if ceiling is not None and chosen > ceiling:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The use-by cannot be later than {timeutil.local_text(ceiling, tz)}, the earlier of the supplier's date and the lot it is cut from")
            use_by = chosen
        unit = _clean(part.unit)
        qty = part.size * part.count if part.size is not None else part.qty
        pack = f"{part.size:g} {unit} {part.description}"[:120] if part.size is not None else part.description
        child = Lot(code=child_code(db, parent), kind="portion", food_item_id=parent.food_item_id, food_group=parent.food_group, condition=part.condition,
                    supplier_id=parent.supplier_id, supplier_lot=parent.supplier_lot, produced_on=parent.produced_on, expiry_on=parent.expiry_on,
                    use_by=use_by, qty=qty, unit=unit, waste_qty=part.waste, pack_count=part.count, pack_description=pack,
                    tag_number=parent.tag_number, origin=parent.origin, location_id=parent.location_id, created_by=user.id, created_at=now, temp_c=body.temp_c,
                    refrozen=parent.condition in ("frozen", "thawed") and part.condition == "frozen", vacuum_packed=part.condition == "frozen" and part.vacuum_packed, marinated=part.marinated)
        why = []
        # the temperature is the food's own while it is being cut, so it is held to the limit for the state it is in
        # (the lot's), not the shelf the portion is going to: chilled fish cut at 3.8 C and then frozen is fine
        state = parent.condition if parent.condition in limits else "chilled_raw"  # thawed food is held to the chilled limit
        limit = limits[state]
        if body.temp_c is not None and body.temp_c > Decimal(str(limit)):
            why.append(f"{body.temp_c:g} C is above the {limit:g} C limit for {CONDITIONS[parent.condition].lower()} food")
        if part.condition != "frozen" and body.minutes_out is not None and body.minutes_out > OUT_OF_FRIDGE_MAX_MINUTES:
            why.append(f"{body.minutes_out} minutes out of refrigeration is over the {OUT_OF_FRIDGE_MAX_MINUTES} minute limit")
        if why:
            child.status = "on_hold"
        db.add(child)
        db.flush()
        db.add(LotLink(parent_id=parent.id, child_id=child.id))
        made.append(child)
        measured = ", ".join(x for x in (f"{body.temp_c:g} C" if body.temp_c is not None else "", f"{body.minutes_out} min out of refrigeration" if body.minutes_out is not None else "") if x)
        if measured:
            db.add(LotEvent(lot_id=child.id, kind="portioning", detail=f"Portioned at {measured}"[:300], user_id=user.id, at=now))
        if child.refrozen:
            late = f". Frozen again after the defrosted use-by ({defrost_use_by}) had passed" if late_defrost else ""
            db.add(LotEvent(lot_id=child.id, kind="status", detail=f"Flag: possible refreezing. {parent.code} was {'defrosted' if parent.condition == 'thawed' else 'frozen'} and this portion is frozen again{late}"[:300], user_id=user.id, at=now))
        if why:
            held.append(child)
            db.add(LotEvent(lot_id=child.id, kind="status", detail=("Held when portioned: " + "; ".join(why))[:300], user_id=user.id, at=now))
        if not _portion_taken(db, part.description):
            db.add(PortionName(name=part.description, food_item_id=parent.food_item_id))
            db.flush()
    codes = ", ".join(c.code for c in made)
    db.add(LotEvent(lot_id=parent.id, kind="split", detail=f"Split into {codes}"[:300], user_id=user.id, at=now))
    if body.finish_parent:
        parent.status = "used_up"
        db.add(LotEvent(lot_id=parent.id, kind="status", detail="Used up after splitting", user_id=user.id, at=now))
    audit(db, user, "lot.split", "lot", parent.id, None, {"parent": parent.code, "children": [c.code for c in made],
                                                          "temp_c": float(body.temp_c) if body.temp_c is not None else None, "minutes_out": body.minutes_out,
                                                          "held": [c.code for c in held], **({"refrozen_after_defrosted_use_by": defrost_use_by} if late_defrost else {})})
    _commit(db)
    maps = _maps(db)
    warnings = []
    if parent.condition == "thawed" and parent.thawed_at and not _finished(db, parent):
        warnings.append(f"Defrosting of {parent.code} is not finished yet. Record the time out in the Defrosting log or on the lot")
    if late_defrost:
        warnings.append(f"The defrosted use-by of {parent.code} ({defrost_use_by}) had passed. The portions are frozen again and flagged as refrozen")
    return {"parent": _lot(parent, maps, now), "lots": [_lot(c, maps, now) for c in made], "warnings": warnings}


def _mix_code(db: Session, tz: str, now: datetime) -> str:
    prefix = f"MX-{timeutil.to_local(now, tz).strftime('%y%m%d')}"
    number = (db.scalar(select(func.count()).select_from(Lot).where(Lot.code.like(f"{prefix}-%"))) or 0) + 1
    while db.scalar(select(Lot.id).where(Lot.code == f"{prefix}-{number}")):
        number += 1
    return f"{prefix}-{number}"


def _amount(qty: Decimal | None, unit: str | None) -> str:
    return " ".join(x for x in (_plain(qty) if qty is not None else "", unit or "") if x)


@router.post("/mix", status_code=201)
def make_mix(body: MixIn, user: User = Depends(require("lot.split")), db: Session = Depends(get_db)):
    """A butcher makes one new lot from several (burger patties from different beef): each source gives an amount, the new lot has its own code and label, and its use-by can never be
    later than the earliest of the lots that went in. The lot page and the recall follow every source."""
    item = db.get(FoodItem, body.food_item_id)
    if not item or not item.active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pick the food item this makes")
    now = timeutil.utc_now()
    ids = [x.lot_id for x in body.sources]
    if len(set(ids)) != len(ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Each lot can only go in once; put the total amount from it in one line")
    sources = []
    for entry in body.sources:
        lot = _get(db, user, entry.lot_id)
        reason = usable(lot, now)
        if reason:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{reason}, so it cannot go into a mix")
        if lot.condition == "frozen":
            raise HTTPException(status.HTTP_409_CONFLICT, f"{lot.code} is frozen. Defrost it first (open the lot and press Defrost this lot), then use it in the mix")
        left = balance(db, lot)
        if left is None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{lot.code} has no quantity recorded, so the amount going into the mix cannot be checked. A manager can correct the quantity on the delivery")
        if entry.qty > Decimal(str(left["left"])):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Only {left['left']:g} {lot.unit} of {lot.code} is left, not {_plain(entry.qty)}")
        sources.append((lot, entry))
    first = sources[0][0]
    if any(x.location_id != first.location_id for x, _ in sources):
        raise HTTPException(status.HTTP_409_CONFLICT, "These lots are at different places. A mix is made from lots in one kitchen")
    thawed = any(x.condition == "thawed" for x, _ in sources)
    if thawed and body.condition not in ("thawed", "frozen"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Defrosted food cannot be kept chilled again; make the mix as defrosted, or freeze it (it is then flagged as possibly refrozen)")
    if body.condition == "thawed" and not thawed:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a mix that has defrosted lots in it can be defrosted. Defrost those lots first")
    tz = db.get(Location, first.location_id).timezone
    manager = "lot.manage" in permissions_of(user)
    freezing = body.condition == "frozen"  # food frozen in-house, defrosted or not, starts on the in-house frozen shelf life
    expiry = min((x.expiry_on for x, _ in sources if x.expiry_on), default=None)
    try:
        use_by = use_by_for(db, item.food_group, body.condition, now, None if freezing else expiry, tz, rule_required=True, vacuum=body.vacuum_packed, marinated=body.marinated)
    except LotError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    earliest = min((x.use_by for x, _ in sources if x.use_by), default=None)
    if earliest and (use_by is None or earliest < use_by) and not freezing:
        use_by = earliest  # the shortest-lived lot that went in decides
    if body.use_by:
        chosen = _naive_utc(body.use_by)
        if chosen < now:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "The use-by date is already past")
        if use_by is not None and chosen > use_by and not manager:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a manager can set a use-by later than the shelf-life rule allows")
        caps = [use_by] if freezing else [x for x in (earliest, expiry_end(expiry, tz) if expiry else None) if x]
        if caps and chosen > min(caps):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The use-by cannot be later than {timeutil.local_text(min(caps), tz)}, the earliest of the lots that went in")
        use_by = chosen
    unit = _clean(body.unit)
    qty = body.size * body.count if body.size is not None else body.qty
    pack = f"{body.size:g} {unit} {body.description}"[:120] if body.size is not None else body.description
    suppliers = {x.supplier_id for x, _ in sources}
    origins = list(dict.fromkeys(x.origin for x, _ in sources if x.origin))
    mix = Lot(code=_mix_code(db, tz, now), kind="portion", food_item_id=item.id, food_group=item.food_group, condition=body.condition,
              supplier_id=suppliers.pop() if len(suppliers) == 1 else None, supplier_lot=None, produced_on=None, expiry_on=expiry, use_by=use_by,
              qty=qty, unit=unit, waste_qty=body.waste, pack_count=body.count, pack_description=pack, origin=", ".join(origins)[:60] or None,
              location_id=first.location_id, created_by=user.id, created_at=now, refrozen=thawed and body.condition == "frozen",
              vacuum_packed=body.condition == "frozen" and body.vacuum_packed, marinated=body.marinated)
    db.add(mix)
    db.flush()
    made = ", ".join(f"{x.code} {_amount(e.qty, x.unit)}" for x, e in sources)
    for lot, entry in sources:
        db.add(LotLink(parent_id=lot.id, child_id=mix.id, qty=entry.qty, unit=lot.unit))
        db.add(LotEvent(lot_id=lot.id, kind="mix", detail=f"{_amount(entry.qty, lot.unit)} used in the mix {mix.code}"[:300], user_id=user.id, at=now))
        if entry.finish:
            lot.status = "used_up"
            db.add(LotEvent(lot_id=lot.id, kind="status", detail=f"Used up in the mix {mix.code}", user_id=user.id, at=now))
    if mix.refrozen:
        db.add(LotEvent(lot_id=mix.id, kind="status", detail="Flag: possible refreezing. It was made from defrosted food and is frozen again"[:300], user_id=user.id, at=now))
    if not _portion_taken(db, body.description):
        db.add(PortionName(name=body.description, food_item_id=item.id))
    audit(db, user, "lot.mix", "lot", mix.id, None, {"code": mix.code, "item": item.name, "sources": [{"lot": x.code, "qty": float(e.qty), "unit": x.unit, "finished": e.finish} for x, e in sources]})
    db.commit()
    maps = _maps(db)
    return {"lot": _lot(mix, maps, now), "sources": [_lot(x, maps, now) for x, _ in sources], "made_from": made}


DEFROST_DEFAULTS = {"in_min": -40.0, "in_max": -18.0, "out_min": 0.0, "out_max": 5.0}  # the Defrosting log template's own limits


def _max_defrost(db: Session) -> timedelta | None:
    """The longest a defrost may run before its time out is recorded (setting, 0 = no limit)."""
    hours = int(get_setting(db, "defrost.max_hours") or 0)
    return timedelta(hours=hours) if hours > 0 else None


def _cap_unfinished(db: Session, use_by: datetime | None, started: datetime) -> datetime | None:
    """While the time out is not recorded the defrosted use-by also stops at the time in plus the longest a defrost may run."""
    longest = _max_defrost(db)
    if longest is None or use_by is None:
        return use_by
    return min(use_by, started + longest)


def _defrost_too_long(db: Session, lot: Lot, when: datetime) -> bool:
    longest = _max_defrost(db)
    return longest is not None and lot.thawed_at is not None and when - lot.thawed_at > longest


def _never_finished(db: Session, lot: Lot, now: datetime) -> bool:
    """Defrosting has run past the longest allowed without its time out: the lot cannot even be frozen again until a manager records the time out."""
    return lot.condition == "thawed" and lot.thawed_at is not None and _defrost_too_long(db, lot, now) and not _finished(db, lot)


NEVER_FINISHED = "Its defrosting never had a time out recorded within the longest allowed, so a manager must record the time out first"


def defrost_limits(db: Session, location_id: int) -> dict:
    """The temperature limits for defrosting: those set on the place's Defrosting monitoring point (its time in and time out checks), else the template's."""
    limits = dict(DEFROST_DEFAULTS)
    point = db.scalar(select(Equipment).where(Equipment.kind == "Defrosting", Equipment.location_id == location_id, Equipment.active.is_(True)).order_by(Equipment.id))
    if point:
        for sched in db.scalars(select(EquipmentSchedule).where(EquipmentSchedule.equipment_id == point.id, EquipmentSchedule.active.is_(True),
                                                                EquipmentSchedule.value_type == "number").order_by(EquipmentSchedule.id)):
            side = "in" if sched.phase == "start" else "out" if sched.phase == "finish" else None
            if side and sched.min_value is not None and sched.max_value is not None:
                limits[f"{side}_min"], limits[f"{side}_max"] = float(sched.min_value), float(sched.max_value)
    return limits


def _log_defrost(db: Session, user: User, lot: Lot, phase: str, value: Decimal | None, comment: str, at: datetime | None = None) -> dict:
    """Also writes the matching entry in the location's Defrosting monitoring log (time in on thawing, time out when defrosting is finished), linked to the lot.
    It never blocks the lot itself: when the log cannot take it (no point set up, a thermometer or scan needed, already recorded) the reason comes back instead."""
    from .monitoring import ReadingIn, _record
    point = db.scalar(select(Equipment).where(Equipment.kind == "Defrosting", Equipment.location_id == lot.location_id, Equipment.active.is_(True)).order_by(Equipment.id))
    sched = point and db.scalar(select(EquipmentSchedule).where(EquipmentSchedule.equipment_id == point.id, EquipmentSchedule.active.is_(True), EquipmentSchedule.phase == phase,
                                                              EquipmentSchedule.value_type == "number").order_by(EquipmentSchedule.id))
    if not sched:
        return {"recorded": False, "note": "No Defrosting monitoring point is set up here, so only the lot record was made"}
    if value is None:
        return {"recorded": False, "note": f"No temperature was given, so the {phase == 'start' and 'time in' or 'time out'} is on the lot only and not in the {point.name} log"}
    start_id = None
    if phase == "finish":
        start_id = db.scalar(select(TemperatureReading.id).join(ReadingLot, ReadingLot.reading_id == TemperatureReading.id).where(
            ReadingLot.lot_id == lot.id, TemperatureReading.equipment_id == point.id, TemperatureReading.rejected_at.is_(None),
            TemperatureReading.schedule_id.in_(select(EquipmentSchedule.id).where(EquipmentSchedule.equipment_id == point.id, EquipmentSchedule.phase == "start"))).order_by(TemperatureReading.id.desc()))
        if start_id is None:
            return {"recorded": False, "note": "This lot has no time in entry in the Defrosting log, so only the lot record was made"}
    try:
        from .monitoring import FROM_LOT
        marker = FROM_LOT.set(True)
        try:
            with db.begin_nested():
                body = ReadingIn(equipment_id=point.id, schedule_id=sched.id, value=value, lot_ids=[lot.id] if phase == "start" else [], start_reading_id=start_id, comment=comment[:1000])
                reading = _record(db, user, body, at=at)
        finally:
            FROM_LOT.reset(marker)
        return {"recorded": True, "reading_id": reading.id, "note": f"Also recorded in the {point.name} log"}
    except HTTPException as exc:
        return {"recorded": False, "note": f"Not added to the {point.name} log: {exc.detail}"}


DEFROST_METHODS = {"chiller": "In the chiller (0 to 4 C)", "cold_water": "Under cold running water", "microwave": "Microwave"}


def defrost_method_text(method: str | None, other: str | None) -> str | None:
    """The readable method kept on the lot; 'other' needs the words typed."""
    if method is None:
        return None
    if method == "other":
        text = _clean(other)
        if not text:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Type the defrosting method")
        return text[:40]
    return DEFROST_METHODS[method]


_DEFER_COMMIT: ContextVar[bool] = ContextVar("defer_commit", default=False)  # defrost and portion in one go: nothing is saved until both steps worked


def _commit(db: Session) -> None:
    db.flush() if _DEFER_COMMIT.get() else db.commit()


BACK_DATED_REASONS = {"forgot": "Forgot to record it on the day", "busy": "Recorded late after a busy shift", "system_down": "The app or tablet was not available", "paper_record": "Entered from a paper record"}


class ThawIn(BaseModel):
    method: Literal["chiller", "cold_water", "microwave", "other"] | None = None  # how it is defrosted
    method_other: str | None = Field(default=None, max_length=30)
    temp_c: Decimal = Field(ge=-60, le=80)  # the lot's temperature as defrosting starts, as the defrosting log's time in
    qty: Decimal | None = Field(default=None, gt=0, le=1000000)  # how much of the lot is being thawed, in the lot's unit; empty is the whole lot
    packs: int | None = Field(default=None, ge=1, le=10000)  # with a lot counted in packs and no qty: how many packs to defrost. With a qty: how many packs that amount is split into
    started_at: datetime | None = None  # when defrosting started, if earlier than now (entered late)
    finished_at: datetime | None = None  # optional: when it finished, if it already has
    core_temp_c: Decimal | None = Field(default=None, ge=-60, le=80)  # core temperature at the finish; needed with finished_at
    back_dated_reason: Literal["forgot", "busy", "system_down", "paper_record"] | None = None  # a defrost that already ran past its use-by is recorded only with a reason, chosen from the list

    @model_validator(mode="after")
    def _finish_needs_a_temperature(self):
        if self.finished_at is not None and self.core_temp_c is None:
            raise ValueError("Enter the core temperature for the time out")
        return self


class DefrostedIn(BaseModel):
    fully_defrosted: bool
    temp_c: Decimal = Field(ge=-60, le=80)  # core temperature once defrosted, as the defrosting log's time out


class IssueIn(BaseModel):
    location_id: int  # the outlet the food goes to
    qty: Decimal | None = Field(default=None, gt=0, le=1000000)  # in the lot's unit; empty is all that is left
    packs: int | None = Field(default=None, ge=1, le=10000)  # with a lot counted in packs and no qty: how many packs to issue. With a qty: how many packs that amount is cut into
    note: str | None = Field(default=None, max_length=200)


@router.post("/{lot_id}/issue", status_code=201)
def issue_lot(lot_id: int, body: IssueIn, user: User = Depends(require("lot.split")), db: Session = Depends(get_db)):
    """Sends all or part of a lot to another location (an outlet): the amount becomes its own lot there, linked to this one, with the same storage and use-by, and gets its own label."""
    lot = _get(db, user, lot_id)
    now = timeutil.utc_now()
    reason = usable(lot, now)
    if reason:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{reason}, so it cannot be issued")
    dest = db.get(Location, body.location_id)  # any outlet, not only the user's own locations: food goes where it is needed
    if not dest:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Location not found")
    if not dest.active:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{dest.name} is not active")
    if dest.id == lot.location_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a different location from the one the lot is in")
    if lot.condition == "thawed" and lot.thawed_at is not None and not _finished(db, lot):
        raise HTTPException(status.HTTP_409_CONFLICT, "Defrosting of this lot is not finished. Record the time out first, then issue it")
    left = balance(db, lot)
    pack_size = Decimal(str(lot.qty)) / lot.pack_count if lot.qty and lot.pack_count and lot.pack_count > 1 else None  # the weight of one pack of a lot counted in packs
    qty_in = body.qty
    if body.packs is not None and qty_in is None:  # by the number of packs: the weight follows
        if left is None or pack_size is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "This lot is not counted in packs of a known weight, so enter how much to issue")
        packs_left = int(Decimal(str(left["left"])) / pack_size + Decimal("0.000001"))
        if body.packs > packs_left:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Only {packs_left} pack{'s' if packs_left != 1 else ''} of this lot {'are' if packs_left != 1 else 'is'} left to issue")
        qty_in = (pack_size * body.packs).quantize(Decimal("0.001"))
    if left is None:
        if body.qty is not None or body.packs is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "This lot has no recorded quantity, so it can only be issued whole")
        amount, unit, finish = None, lot.unit, True
    else:
        amount = qty_in if qty_in is not None else Decimal(str(left["left"]))
        if float(amount) <= 0:
            raise HTTPException(status.HTTP_409_CONFLICT, "Nothing is left of this lot to issue")
        if float(amount) > left["left"] + 1e-9:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Only {left['left']:g} {left['unit']} of this lot is left to issue")
        unit, finish = lot.unit, float(amount) >= left["left"] - 1e-9
    said = f"{amount:g} {unit}" if amount is not None else "the whole lot"
    packs, each = 1, None  # how many packs the issued food is in: asked for, or the packs of a lot counted in packs when everything left goes
    if amount is not None and body.packs is not None and body.packs > 1:
        packs = body.packs
    elif amount is not None and body.packs is None and body.qty is None and pack_size is not None:
        whole_packs = round(float(amount / pack_size))
        packs = whole_packs if whole_packs > 1 and abs(float(amount) - whole_packs * float(pack_size)) < 0.005 else 1
    if packs > 1:
        each = float((amount / packs).quantize(Decimal("0.001")))
        said = f"{amount:g} {unit} ({packs} packs of {each:g} {unit})"
    child = Lot(code=child_code(db, lot), kind="portion", food_item_id=lot.food_item_id, food_group=lot.food_group, condition=lot.condition, thawed_at=lot.thawed_at, thawed_by=lot.thawed_by,
                supplier_id=lot.supplier_id, supplier_lot=lot.supplier_lot, produced_on=lot.produced_on, expiry_on=lot.expiry_on, use_by=lot.use_by, qty=amount, unit=unit,
                pack_count=packs, pack_description=f"{each:g} {unit}" if packs > 1 else f"{said} issued to {dest.name}"[:120], tag_number=lot.tag_number, origin=lot.origin, location_id=dest.id, created_by=user.id, created_at=now,
                refrozen=lot.refrozen, vacuum_packed=lot.vacuum_packed, marinated=lot.marinated, defrost_method=lot.defrost_method)
    db.add(child)
    db.flush()
    db.add(LotLink(parent_id=lot.id, child_id=child.id))
    extra = f". {_clean(body.note)}" if body.note and _clean(body.note) else ""
    db.add(LotEvent(lot_id=lot.id, kind="issue", detail=f"Issued {said} to {dest.name} as {child.code}{extra}"[:300], user_id=user.id, at=now))
    db.add(LotEvent(lot_id=child.id, kind="issue", detail=f"Issued from {lot.code} ({db.get(Location, lot.location_id).name}) to {dest.name}{extra}"[:300], user_id=user.id, at=now))
    if finish:
        lot.status = "used_up"
        db.add(LotEvent(lot_id=lot.id, kind="status", detail=f"Used up: everything issued to {dest.name}", user_id=user.id, at=now))
    audit(db, user, "lot.issue", "lot", lot.id, None, {"child": child.code, "to": dest.name, "qty": float(amount) if amount is not None else None, "unit": unit})
    db.commit()
    return {**_lot(child, _maps(db), now), "from_code": lot.code, "parent_used_up": finish}


@router.post("/{lot_id}/thaw")
def thaw_lot(lot_id: int, body: ThawIn, user: User = Depends(require("lot.split")), db: Session = Depends(get_db)):
    """A frozen lot becomes defrosted: its use-by is reset by the defrosted shelf-life rule, never past the supplier's expiry. A lot frozen again can be defrosted again; each defrost counts from its own start time. The temperature going in is recorded like the defrosting log's time in."""
    lot = _get(db, user, lot_id)
    now = timeutil.utc_now()
    reason = usable(lot, now)
    if reason:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{reason}, so it cannot be defrosted")
    if lot.condition != "frozen":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a frozen lot can be defrosted" if lot.condition != "thawed" else "This lot is already defrosted and cannot be defrosted again")
    tz = db.get(Location, lot.location_id).timezone
    method = defrost_method_text(body.method, body.method_other)
    at = _naive_utc(body.started_at) if body.started_at else now
    fin_at = _naive_utc(body.finished_at) if body.finished_at else None
    if at > now + timedelta(minutes=2):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The time defrosting started cannot be in the future")
    if at < lot.created_at:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Defrosting cannot start before the lot was received")
    again_from = _refrozen_at(db, lot)
    if again_from is not None and at < again_from:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Defrosting cannot start before the lot was frozen again")
    if fin_at is not None and not at <= fin_at <= now + timedelta(minutes=2):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The time out must be after the time in and not in the future")
    try:
        use_by = use_by_for(db, lot.food_group, "thawed", fin_at or at, lot.expiry_on, tz, rule_required=True)  # the defrosted shelf life starts when defrosting is finished; until then it counts from the time in
    except LotError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    if fin_at is None:
        use_by = _cap_unfinished(db, use_by, at)
    back_dated = ""
    if use_by is not None and use_by <= now:
        if body.back_dated_reason is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Defrosting {'finished' if fin_at else 'started'} {timeutil.local_text(fin_at or at, tz)}, so its defrosted use-by was {timeutil.local_text(use_by, tz)}, which has passed. "
                                "If it really happened, record it as a back-dated entry and choose why it is late; the lot is then kept only as a record, past its use-by")
        back_dated = BACK_DATED_REASONS[body.back_dated_reason]
    limits = defrost_limits(db, lot.location_id)
    warnings = []
    temp = float(body.temp_c)
    if not limits["in_min"] <= temp <= limits["in_max"]:
        warnings.append(f"{temp:g} C is outside the {limits['in_min']:g} to {limits['in_max']:g} C a frozen lot should be at when defrosting starts")
    left = balance(db, lot)
    partial = False
    qty_in = body.qty
    pack_size = Decimal(str(lot.qty)) / lot.pack_count if lot.qty and lot.pack_count and lot.pack_count > 1 else None  # the weight of one pack of a lot counted in packs
    if body.packs is not None and qty_in is None:  # by the number of packs: the weight follows
        if left is None or pack_size is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "This lot is not counted in packs of a known weight, so enter how much to defrost")
        packs_left = int(Decimal(str(left["left"])) / pack_size + Decimal("0.000001"))
        if body.packs > packs_left:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Only {packs_left} pack{'s' if packs_left != 1 else ''} of this lot {'are' if packs_left != 1 else 'is'} left to defrost")
        qty_in = (pack_size * body.packs).quantize(Decimal("0.001"))
    if qty_in is not None:
        if left is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "This lot has no recorded quantity, so it can only be defrosted whole")
        if float(qty_in) > left["left"] + 1e-9:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Only {left['left']:g} {left['unit']} of this lot is left to defrost")
        partial = float(qty_in) < left["left"] - 1e-9
    was_packs = (lot.pack_count, lot.pack_description)  # kept in the audit so an undone defrost can put the lot back as it was
    if body.packs is not None and body.packs > 1 and left is not None and not partial and pack_size is None and lot.qty and (lot.pack_count or 1) == 1:  # the whole container is defrosted and cut into packs: the lot is now counted in them
        each = (Decimal(str(left["left"])) / body.packs).quantize(Decimal("0.001"))
        lot.pack_count, lot.pack_description = body.packs, f"{each:g} {lot.unit}"[:120]
    if partial:  # part of the lot: that amount is split off as its own thawed lot and the rest stays frozen
        if lot.use_by and lot.use_by < use_by:
            use_by = lot.use_by
        amount, unit = qty_in, lot.unit
        packs = body.packs or 1
        each = float((amount / packs).quantize(Decimal("0.001")))
        split_text = f", {packs} packs of {each:g} {unit}" if packs > 1 else ""
        child = Lot(code=child_code(db, lot), kind="portion", food_item_id=lot.food_item_id, food_group=lot.food_group, condition="thawed", thawed_at=at, thawed_by=user.id,
                    supplier_id=lot.supplier_id, supplier_lot=lot.supplier_lot, produced_on=lot.produced_on, expiry_on=lot.expiry_on, use_by=use_by, qty=amount, unit=unit,
                    pack_count=packs, pack_description=f"{each:g} {unit}" if packs > 1 else f"{amount:g} {unit} defrosted", tag_number=lot.tag_number, origin=lot.origin, location_id=lot.location_id,
                    created_by=user.id, created_at=now, temp_c=body.temp_c, defrost_method=method)
        db.add(child)
        db.flush()
        db.add(LotLink(parent_id=lot.id, child_id=child.id))
        db.add(LotEvent(lot_id=lot.id, kind="split", detail=f"Defrosted {amount:g} {unit} as {child.code}; the rest of {lot.code} stays frozen"[:300], user_id=user.id, at=now))
        detail = f"Defrosting started at {temp:g} C{f', {method}' if method else ''} ({amount:g} {unit}{split_text} taken from {lot.code}); use by {timeutil.local_text(use_by, tz)}" + (f". Warning: {warnings[0]}" if warnings else "")
        if back_dated:
            detail = f"Back-dated record, already past its use-by: {back_dated}. " + detail
        db.add(LotEvent(lot_id=child.id, kind="thaw", detail=detail[:300], user_id=user.id, at=at))
        audit(db, user, "lot.thaw", "lot", lot.id, None, {"child": child.code, "qty": float(amount), "unit": unit, "use_by": iso(use_by), "temp_c": temp, "warnings": warnings, **({"back_dated_reason": back_dated} if back_dated else {})})
        log = _log_defrost(db, user, child, "start", body.temp_c, f"Defrosted from the lot: {amount:g} {unit} of {lot.code}" + (f". Method: {method}" if method else ""), at=at if at != now else None)
        fin = _finish(db, user, child, True, body.core_temp_c, fin_at, now, restart=False) if fin_at else None
        _commit(db)
        return {**_lot(child, _maps(db), now), "warnings": warnings, "partial": True, "packs": packs, "parent_code": lot.code, "monitoring": log, "finish": fin}
    was = lot.use_by
    was_thawed = (lot.thawed_at, lot.thawed_by, lot.defrost_method)  # kept so an undo of this round can put the earlier round back
    lot.condition, lot.thawed_at, lot.thawed_by, lot.use_by, lot.defrost_method = "thawed", at, user.id, use_by, method
    detail = f"Defrosting started at {temp:g} C{f', {method}' if method else ''}; use by {timeutil.local_text(use_by, tz)}" + (f". Warning: {warnings[0]}" if warnings else "")
    if back_dated:
        detail = f"Back-dated record, already past its use-by: {back_dated}. " + detail
    db.add(LotEvent(lot_id=lot.id, kind="thaw", detail=detail[:300], user_id=user.id, at=at))
    audit(db, user, "lot.thaw", "lot", lot.id, {"use_by": iso(was), "pack_count": was_packs[0], "pack_description": was_packs[1], "thawed_at": iso(was_thawed[0]), "thawed_by": was_thawed[1], "defrost_method": was_thawed[2]}, {"use_by": iso(use_by), "temp_c": temp, "warnings": warnings, **({"back_dated_reason": back_dated} if back_dated else {})})
    log = _log_defrost(db, user, lot, "start", body.temp_c, "Defrosted from the lot" + (f". Method: {method}" if method else ""), at=at if at != now else None)
    fin = _finish(db, user, lot, True, body.core_temp_c, fin_at, now, restart=False) if fin_at else None
    _commit(db)
    return {**_lot(lot, _maps(db), now), "warnings": warnings, "partial": False, "packs": lot.pack_count or 1, "monitoring": log, "finish": fin}


class DefrostPortionIn(BaseModel):
    thaw: ThawIn
    split: SplitIn


@router.post("/{lot_id}/defrost-and-portion", status_code=201)
def defrost_and_portion(lot_id: int, body: DefrostPortionIn, user: User = Depends(require("lot.split")), db: Session = Depends(get_db)):
    """Defrosting (time in and time out) and portioning in one save, for a butcher or manager: everything is saved or nothing is. If the defrost already ran past its defrosted use-by,
    the portions can still be frozen again; they are flagged as refrozen and the history says the defrosted use-by had passed."""
    if body.thaw.finished_at is None or body.thaw.core_temp_c is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter the time out and the core temperature: defrosting is finished before the food is portioned")
    token = _DEFER_COMMIT.set(True)
    try:
        thawed = thaw_lot(lot_id, body.thaw, user, db)
        result = split_lot(thawed["id"], body.split, user, db)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        _DEFER_COMMIT.reset(token)
    return {**result, "defrosted": thawed}


def _finished_sql():
    """Defrosting of the lot's current round is recorded as finished: a time out at or after the time in that started it. An earlier round's time out does not count."""
    return select(LotEvent.id).where(LotEvent.lot_id == Lot.id, LotEvent.kind == "defrosted", LotEvent.at >= Lot.thawed_at).exists()


def _finished(db: Session, lot: Lot) -> bool:
    return lot.thawed_at is not None and bool(db.scalar(select(LotEvent.id).where(LotEvent.lot_id == lot.id, LotEvent.kind == "defrosted", LotEvent.at >= lot.thawed_at).limit(1)))


def _refrozen_at(db: Session, lot: Lot) -> datetime | None:
    """When the lot was last frozen again, or None if it never was."""
    return db.scalar(select(LotEvent.at).where(LotEvent.lot_id == lot.id, LotEvent.kind == "refreeze").order_by(LotEvent.at.desc()).limit(1))


def _defrost_count(db: Session, lot: Lot) -> int:
    """How many times this lot has been defrosted (each defrost start is one)."""
    return int(db.scalar(select(func.count()).select_from(LotEvent).where(LotEvent.lot_id == lot.id, LotEvent.kind == "thaw")) or 0)


def _finish(db: Session, user: User, lot: Lot, fully: bool, temp_c: Decimal, at: datetime | None, now: datetime, log: bool = True, restart: bool = True) -> dict:
    """The time out: fully defrosted and the core temperature, on the lot and in the Defrosting log. `at` is when it really finished, if entered late.
    The defrosted shelf life starts here: once defrosting is finished the use-by is counted again from the time out (until then it was counted from the time in)."""
    when = at or now
    if lot.thawed_at is not None and when < lot.thawed_at - timedelta(minutes=1):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The time out cannot be before the time in ({timeutil.local_text(lot.thawed_at, db.get(Location, lot.location_id).timezone)}) of {lot.code}")
    too_long = _defrost_too_long(db, lot, when)
    if too_long and "lot.manage" not in permissions_of(user):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Defrosting of {lot.code} started more than {int(get_setting(db, 'defrost.max_hours'))} hours before this time out, so only a manager can record it")
    limits = defrost_limits(db, lot.location_id)
    temp = float(temp_c)
    warnings = []
    too_warm = temp > limits["out_max"]
    still_cold = temp < limits["out_min"]
    if too_warm:
        warnings.append(f"{temp:g} C is above the {limits['out_max']:g} C limit once defrosted, so the lot is on hold")
    if still_cold:
        warnings.append(f"{temp:g} C is below {limits['out_min']:g} C, so it is not fully defrosted yet")
    complete = fully and not still_cold
    if too_warm and lot.status == "active":
        lot.status = "on_hold"
    kind = "defrosted" if complete else "defrost_check"
    said = "Defrosting finished" if complete else "Checked, not fully defrosted yet"
    if too_long:
        warnings.append(f"the time out is more than {int(get_setting(db, 'defrost.max_hours'))} hours after the time in")
    restarted = ""
    was_use_by = lot.use_by
    if complete and restart and not too_long and lot.condition == "thawed":  # a time out past the longest defrost is only a late record: it does not give the lot a fresh shelf life
        tz = db.get(Location, lot.location_id).timezone
        try:
            fresh = use_by_for(db, lot.food_group, "thawed", when, lot.expiry_on, tz, rule_required=False)
        except LotError:
            fresh = None
        if fresh is not None:
            lot.use_by = fresh
            restarted = f". Defrosted shelf life counted from now: use by {timeutil.local_text(fresh, tz)}"
    detail = f"{said}: core {temp:g} C" + restarted + (f". Warning: {'; '.join(warnings)}" if warnings else "")
    db.add(LotEvent(lot_id=lot.id, kind=kind, detail=detail[:300], user_id=user.id, at=when))
    audit(db, user, "lot.defrosted", "lot", lot.id, {"use_by": iso(was_use_by)} if restarted else None, {"temp_c": temp, "fully_defrosted": fully, "complete": complete, "warnings": warnings, **({"use_by": iso(lot.use_by)} if restarted else {}), **({"over_max_hours": True} if too_long else {})})
    entry = _log_defrost(db, user, lot, "finish", temp_c, "Defrosting finished, recorded from the lot", at=at) if complete and log else None
    return {"warnings": warnings, "completed": complete, "monitoring": entry}


def defrost_from_log(db: Session, user: User, lots: list[Lot], temp_c: Decimal | None, at: datetime | None) -> None:
    """A time in recorded in the Defrosting log for a frozen lot also starts that lot's defrosting, so the log and the lot never disagree. A lot that cannot be defrosted (no shelf-life rule, on hold) is left as it is."""
    now = timeutil.utc_now()
    when = at or now
    for lot in lots:
        again_from = _refrozen_at(db, lot)
        if lot.condition != "frozen" or usable(lot, now) or when < lot.created_at or (again_from is not None and when < again_from) or (lot.thawed_at is not None and again_from is None):
            continue
        tz = db.get(Location, lot.location_id).timezone
        try:
            use_by = _cap_unfinished(db, use_by_for(db, lot.food_group, "thawed", when, lot.expiry_on, tz, rule_required=True), when)
        except LotError:
            continue
        if use_by is not None and use_by <= now:
            continue
        was_use_by, was_thawed = lot.use_by, (lot.thawed_at, lot.thawed_by, lot.defrost_method)
        lot.condition, lot.thawed_at, lot.thawed_by, lot.use_by = "thawed", when, user.id, use_by
        said = f" at {float(temp_c):g} C" if temp_c is not None else ""
        db.add(LotEvent(lot_id=lot.id, kind="thaw", detail=f"Defrosting started{said} (Defrosting log); use by {timeutil.local_text(use_by, tz)}"[:300], user_id=user.id, at=when))
        audit(db, user, "lot.thaw", "lot", lot.id, {"use_by": iso(was_use_by), "pack_count": lot.pack_count, "pack_description": lot.pack_description, "thawed_at": iso(was_thawed[0]), "thawed_by": was_thawed[1], "defrost_method": was_thawed[2]}, {"use_by": iso(use_by), "temp_c": float(temp_c) if temp_c is not None else None, "from": "defrosting log"})


def finish_from_log(db: Session, user: User, lots: list[Lot], temp_c: Decimal | None, at: datetime | None) -> None:
    """A time out recorded in the Defrosting log finishes the defrosting of the lots it names."""
    if temp_c is None:
        return
    now = timeutil.utc_now()
    for lot in lots:
        if lot.condition != "thawed" or lot.thawed_at is None or _finished(db, lot):
            continue
        if _defrost_too_long(db, lot, at or now) and "lot.manage" not in permissions_of(user):
            continue  # past the longest defrost: the reading is saved but only a manager can finish the lot
        _finish(db, user, lot, True, temp_c, at, now, log=False)


@router.post("/{lot_id}/defrosted")
def finish_defrosting(lot_id: int, body: DefrostedIn, user: User = Depends(require("lot.split")), db: Session = Depends(get_db)):
    """Records that defrosting is finished, like the defrosting log's time out: fully defrosted and the core temperature. Too warm puts the lot on hold; not yet fully defrosted can be recorded again later."""
    lot = _get(db, user, lot_id)
    now = timeutil.utc_now()
    if lot.thawed_at is None or lot.condition != "thawed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a lot that was defrosted here can have its defrosting finished")
    if _finished(db, lot):
        raise HTTPException(status.HTTP_409_CONFLICT, "The defrosting of this lot is already recorded as finished")
    done = _finish(db, user, lot, body.fully_defrosted, body.temp_c, None, now)
    db.commit()
    return {**_lot(lot, _maps(db), now), **done}


class UndoDefrostIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


def _defrost_readings(db: Session, lot: Lot, since: datetime | None = None) -> list[TemperatureReading]:
    """The Defrosting log entries made for a lot: its time in (which names the lot) and the time outs that point back at it. `since` leaves out the rounds before the lot was last frozen again."""
    stmt = select(TemperatureReading).join(ReadingLot, ReadingLot.reading_id == TemperatureReading.id).join(Equipment, Equipment.id == TemperatureReading.equipment_id).where(
        ReadingLot.lot_id == lot.id, Equipment.kind == "Defrosting", TemperatureReading.rejected_at.is_(None))
    if since is not None:
        stmt = stmt.where(TemperatureReading.recorded_at >= since)
    starts = list(db.scalars(stmt))
    ends = list(db.scalars(select(TemperatureReading).where(TemperatureReading.start_reading_id.in_([x.id for x in starts]), TemperatureReading.rejected_at.is_(None)))) if starts else []
    return [*starts, *ends]


def _cut_from(db: Session, lot: Lot) -> Lot | None:
    """The frozen lot a defrosted part was taken from, or None when the whole lot itself was defrosted."""
    parent = db.scalar(select(Lot).join(LotLink, LotLink.parent_id == Lot.id).where(LotLink.child_id == lot.id))
    return parent if parent and db.scalar(select(LotEvent.id).where(LotEvent.lot_id == parent.id, LotEvent.kind == "split", LotEvent.detail.like(f"Defrosted % as {lot.code};%"))) else None


def _defrost_used(db: Session, lot: Lot, what: str = "defrost") -> str | None:
    """Why a defrost (or, with `what`, a cut) can no longer be undone, or None while the lot is still just defrosted: nothing has been made from it, issued, used or checked with it."""
    if lot.status == "on_hold" and db.scalar(select(LotEvent.id).where(LotEvent.lot_id == lot.id, LotEvent.kind == "status", ~LotEvent.detail.like("Held when portioned%"))):  # a hold the cut itself put on is not a reason
        return f"{lot.code} was put on hold, so its {what} can no longer be undone"
    if lot.status not in ("active", "on_hold"):
        return f"{lot.code} is {lot.status.replace('_', ' ')}, so its {what} can no longer be undone"
    if lot.packs_used:
        return f"Packs of {lot.code} were already used, so its {what} can no longer be undone"
    if db.scalar(select(func.count()).select_from(LotLink).where(LotLink.parent_id == lot.id)):
        return f"{lot.code} was already portioned or issued, so its {what} can no longer be undone"
    if db.scalar(select(func.count()).select_from(ReadingLot).join(TemperatureReading, TemperatureReading.id == ReadingLot.reading_id).join(Equipment, Equipment.id == TemperatureReading.equipment_id).where(
            ReadingLot.lot_id == lot.id, Equipment.kind != "Defrosting", TemperatureReading.rejected_at.is_(None))):
        return f"A monitoring check already used {lot.code}, so its {what} can no longer be undone"
    return None


@router.post("/{lot_id}/undo-defrost")
def undo_defrost(lot_id: int, body: UndoDefrostIn, user: User = Depends(any_of("lot.manage", "lot.split")), db: Session = Depends(get_db)):
    """A manager or a butcher takes back a defrost entered by mistake, while the lot has not been used. A whole lot goes back to frozen with its old use-by; a part that was defrosted off a frozen lot is cancelled
    and its quantity goes back to that lot. The lot's defrost history is removed from its timeline, the Defrosting log entries are rejected with the reason, and the undo is kept in the audit log."""
    from .monitoring import void_reading
    lot = _get(db, user, lot_id)
    now, reason = timeutil.utc_now(), _clean(body.reason)
    if lot.condition != "thawed" or lot.thawed_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a defrosted lot can have its defrost undone")
    blocked = _defrost_used(db, lot)
    if blocked:
        raise HTTPException(status.HTTP_409_CONFLICT, blocked)
    parent = cut = _cut_from(db, lot)
    since = _refrozen_at(db, lot)  # only this round of defrosting is undone; an earlier one stays on record
    for reading in _defrost_readings(db, lot, since):
        void_reading(db, user, reading, f"Defrost undone by a manager: {reason}", now)
    if cut:  # a part was defrosted off a frozen lot: the part is cancelled and the frozen lot has its quantity back
        used = blockers(db, lot, frozenset({"lot_event", "lot_link", "reading_lot"}))
        if used:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{lot.code} is used by {', '.join(used)}, so its defrost cannot be undone")
        db.execute(delete(ReadingLot).where(ReadingLot.lot_id == lot.id))
        db.execute(delete(LotEvent).where(LotEvent.lot_id == lot.id))
        db.execute(delete(LotLink).where(LotLink.child_id == lot.id))
        code = lot.code
        db.delete(lot)
        db.add(LotEvent(lot_id=parent.id, kind="undo", detail=f"Defrost of {code} undone by a manager: {reason}. Its quantity is back with {parent.code}"[:300], user_id=user.id, at=now))
        audit(db, user, "lot.undo_defrost", "lot", parent.id, {"cancelled": code}, {"reason": reason})
        db.commit()
        return {**_lot(parent, _maps(db), now), "undone": code, "restored": "quantity"}
    old = db.scalar(select(AuditLog).where(AuditLog.entity == "lot", AuditLog.entity_id == lot.id, AuditLog.action == "lot.thaw").order_by(AuditLog.id.desc()))
    before = (old.before if old and old.before else {}) or {}
    tz = db.get(Location, lot.location_id).timezone
    if before.get("use_by"):
        use_by = _moment(before["use_by"])
    else:  # defrosted before the old date was kept: counted again from when the lot was made
        use_by = use_by_for(db, lot.food_group, "frozen", lot.created_at, lot.expiry_on, tz, rule_required=False, vacuum=bool(lot.vacuum_packed))
    was = lot.use_by
    lot.condition, lot.use_by = "frozen", use_by
    lot.thawed_at = _moment(before["thawed_at"]) if before.get("thawed_at") else None  # an earlier round of defrosting, if this lot was frozen again, goes back as it was
    lot.thawed_by, lot.defrost_method = (before.get("thawed_by"), before.get("defrost_method")) if before.get("thawed_at") else (None, None)
    if "pack_count" in before:
        lot.pack_count, lot.pack_description = before["pack_count"], before["pack_description"]
    if lot.status == "on_hold":  # the hold came from a too-warm core temperature at the end of this defrost
        lot.status = "active"
    gone = delete(LotEvent).where(LotEvent.lot_id == lot.id, LotEvent.kind.in_(("thaw", "defrosted", "defrost_check")))
    db.execute(gone.where(LotEvent.at >= since) if since is not None else gone)
    db.add(LotEvent(lot_id=lot.id, kind="undo", detail=f"Defrost undone by a manager: {reason}. Back to frozen, use by {timeutil.local_text(use_by, tz) if use_by else 'not set'}"[:300], user_id=user.id, at=now))
    audit(db, user, "lot.undo_defrost", "lot", lot.id, {"use_by": iso(was), "condition": "thawed"}, {"use_by": iso(use_by), "condition": "frozen", "reason": reason})
    db.commit()
    return {**_lot(lot, _maps(db), now), "undone": lot.code, "restored": "frozen"}


class UndoCutIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


def _undo_cut_blocked(db: Session, lot: Lot) -> str | None:
    """Why the cut that made this portion cannot be undone, or None while nothing has been done with it."""
    if lot.kind != "portion":
        return "Only a portion has a cut to undo"
    if parent_count(db, lot.id) > 1:
        return f"{lot.code} is a mix of several lots, so use Undo this mix"
    if not db.scalar(select(func.count()).select_from(LotLink).where(LotLink.child_id == lot.id)):
        return "This portion has no lot it was cut from"
    if _cut_from(db, lot) is not None:
        return f"{lot.code} was defrosted off a frozen lot, so use Undo defrost"
    return _defrost_used(db, lot, "cut")


@router.post("/{lot_id}/undo-cut")
def undo_cut(lot_id: int, body: UndoCutIn, user: User = Depends(any_of("lot.manage", "lot.split")), db: Session = Depends(get_db)):
    """A manager or a butcher takes back a portion cut by mistake, while nothing has been done with it: the portion is cancelled and its quantity (waste included) is back with the lot it was cut from.
    If that lot was marked used up by the same cut, it is active again. The undo (who, when and why) is kept in the lot's history and the audit log."""
    from .monitoring import void_reading
    lot = _get(db, user, lot_id)
    now, reason = timeutil.utc_now(), _clean(body.reason)
    blocked = _undo_cut_blocked(db, lot)
    if blocked:
        raise HTTPException(status.HTTP_409_CONFLICT, blocked)
    parent = db.scalar(select(Lot).join(LotLink, LotLink.parent_id == Lot.id).where(LotLink.child_id == lot.id))
    used = blockers(db, lot, frozenset({"lot_event", "lot_link", "reading_lot"}))
    if used:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{lot.code} is used by {', '.join(used)}, so its cut cannot be undone")
    for reading in _defrost_readings(db, lot):
        void_reading(db, user, reading, f"Cut undone by a manager: {reason}", now)
    code, qty, unit = lot.code, lot.qty, lot.unit
    reopened = bool(parent.status == "used_up" and db.scalar(select(LotEvent.id).where(LotEvent.lot_id == parent.id, LotEvent.kind == "status", LotEvent.detail == "Used up after splitting", LotEvent.at == lot.created_at)))
    db.execute(delete(ReadingLot).where(ReadingLot.lot_id == lot.id))
    db.execute(delete(LotEvent).where(LotEvent.lot_id == lot.id))
    db.execute(delete(LotLink).where(LotLink.child_id == lot.id))
    db.delete(lot)
    if reopened:
        parent.status = "active"
    db.add(LotEvent(lot_id=parent.id, kind="undo", detail=f"Cut of {code} undone by a manager: {reason}. Its quantity is back with {parent.code}" + (" and the lot is active again" if reopened else ""), user_id=user.id, at=now))
    audit(db, user, "lot.undo_cut", "lot", parent.id, {"cancelled": code, "qty": float(qty) if qty is not None else None, "unit": unit}, {"reason": reason, "reopened": reopened})
    db.commit()
    return {**_lot(parent, _maps(db), now), "undone": code, "restored_to": parent.code}


def _undo_mix_blocked(db: Session, lot: Lot) -> str | None:
    """Why a mix cannot be taken back, or None while nothing has been done with it."""
    if lot.kind != "portion" or parent_count(db, lot.id) < 2:
        return "This lot is not a mix"
    return _defrost_used(db, lot, "mix")


@router.post("/{lot_id}/undo-mix")
def undo_mix(lot_id: int, body: UndoCutIn, user: User = Depends(any_of("lot.manage", "lot.split")), db: Session = Depends(get_db)):
    """A manager or a butcher takes back a mix made by mistake, while nothing has been done with it: the mix is cancelled and each lot gets back what went in.
    A lot used up by this mix is active again. Who, when and why is kept in each lot's history and the audit log."""
    lot = _get(db, user, lot_id)
    now, reason = timeutil.utc_now(), _clean(body.reason)
    blocked = _undo_mix_blocked(db, lot)
    if blocked:
        raise HTTPException(status.HTTP_409_CONFLICT, blocked)
    used = blockers(db, lot, frozenset({"lot_event", "lot_link", "reading_lot"}))
    if used:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{lot.code} is used by {', '.join(used)}, so the mix cannot be undone")
    parents = list(db.execute(select(Lot, LotLink.qty, LotLink.unit).join(LotLink, LotLink.parent_id == Lot.id).where(LotLink.child_id == lot.id).order_by(Lot.id)))
    code = lot.code
    db.execute(delete(ReadingLot).where(ReadingLot.lot_id == lot.id))
    db.execute(delete(LotEvent).where(LotEvent.lot_id == lot.id))
    db.execute(delete(LotLink).where(LotLink.child_id == lot.id))
    db.delete(lot)
    back = []
    for parent, put_in, unit in parents:
        reopened = parent.status == "used_up" and bool(db.scalar(select(LotEvent.id).where(LotEvent.lot_id == parent.id, LotEvent.kind == "status", LotEvent.detail == f"Used up in the mix {code}")))
        if reopened:
            parent.status = "active"
        db.add(LotEvent(lot_id=parent.id, kind="undo", detail=f"Mix {code} undone: {reason}. {_amount(put_in, unit)} is back with {parent.code}" + (" and the lot is active again" if reopened else ""), user_id=user.id, at=now))
        back.append({"lot": parent.code, "qty": float(put_in) if put_in is not None else None, "unit": unit, "reopened": reopened})
    audit(db, user, "lot.undo_mix", "lot", parents[0][0].id, {"cancelled": code, "sources": back}, {"reason": reason})
    db.commit()
    return {"undone": code, "restored": back}


class RefreezeIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)
    vacuum_packed: bool = False


@router.post("/{lot_id}/refreeze")
def refreeze_lot(lot_id: int, body: RefreezeIn, user: User = Depends(any_of("lot.manage", "lot.split")), db: Session = Depends(get_db)):
    """A defrosted lot is frozen again: it keeps its code and history, is flagged as possibly refrozen (the label says so) and gets the in-house frozen shelf life counted from now.
    A manager or a butcher may do it; the reason and who did it are kept on the lot and in the audit log."""
    lot = _get(db, user, lot_id)
    now, reason = timeutil.utc_now(), _clean(body.reason)
    if lot.condition != "thawed":  # a portion cut from a defrosted lot has no defrost of its own on record, and can still go back in the freezer
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a defrosted lot can be frozen again")
    blocked = usable(lot, now)
    late = bool(blocked) and lot.status == "active" and bool(lot.use_by and lot.use_by < now)  # past its defrosted use-by: it may still be frozen again, and that is flagged
    if blocked and not late:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{blocked}, so it cannot be frozen again")
    if late and _never_finished(db, lot, now):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{blocked}. {NEVER_FINISHED}")
    tz = db.get(Location, lot.location_id).timezone
    try:
        use_by = use_by_for(db, lot.food_group, "frozen", now, None, tz, rule_required=True, vacuum=body.vacuum_packed, marinated=bool(lot.marinated))
    except LotError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    if use_by is not None and use_by <= now:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The lot would already be past its use-by date")
    was = lot.use_by
    lot.condition, lot.refrozen, lot.use_by, lot.vacuum_packed = "frozen", True, use_by, body.vacuum_packed
    after = f" after the defrosted use-by ({timeutil.local_text(was, tz)}) had passed" if late else ""
    db.add(LotEvent(lot_id=lot.id, kind="refreeze", detail=f"Frozen again{after} (possibly refrozen): {reason}. Use by {timeutil.local_text(use_by, tz) if use_by else 'not set'}"[:300], user_id=user.id, at=now))
    audit(db, user, "lot.refreeze", "lot", lot.id, {"condition": "thawed", "use_by": iso(was)}, {"condition": "frozen", "use_by": iso(use_by), "reason": reason, **({"after_defrosted_use_by": True} if late else {})})
    db.commit()
    return _lot(lot, _maps(db), now)


class BulkStatusIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100)
    status: Literal["used_up", "discarded"]
    note: str | None = Field(default=None, max_length=300)


@router.post("/status-bulk")
def set_status_bulk(body: BulkStatusIn, user: User = Depends(any_of("lot.split", "lot.manage")), db: Session = Depends(get_db)):
    """Several active lots marked used up or discarded together (ticked in the Lots list). A lot that is not active, or is outside the user's locations, is left as it is and reported."""
    note = _clean(body.note)
    if body.status == "discarded" and (note is None or len(note) < 3):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Say why in a few words")
    now = timeutil.utc_now()
    changed, skipped = [], []
    for lot_id in dict.fromkeys(body.ids):
        lot = db.get(Lot, lot_id)
        if lot is None:
            skipped.append({"id": lot_id, "code": None, "why": "Lot not found"})
            continue
        try:
            check_location(user, db, lot.location_id)
        except HTTPException:
            skipped.append({"id": lot.id, "code": lot.code, "why": "Not one of your locations"})
            continue
        if lot.status != "active":
            skipped.append({"id": lot.id, "code": lot.code, "why": f"Already {lot.status.replace('_', ' ')}"})
            continue
        lot.status = body.status
        db.add(LotEvent(lot_id=lot.id, kind="status", detail=f"active to {body.status.replace('_', ' ')}" + (f": {note}" if note else ""), user_id=user.id, at=now))
        audit(db, user, "lot.status", "lot", lot.id, {"status": "active"}, {"status": body.status, "note": note, "bulk": True})
        changed.append(lot.code)
    db.commit()
    return {"changed": len(changed), "codes": changed, "skipped": skipped}


class EraseIn(BaseModel):
    confirm_code: str = Field(max_length=100)  # the lot's code, typed by the manager
    reason: str = Field(min_length=3, max_length=300)


def _readings_blockers(db: Session, reading_ids: set[int]) -> list[str]:
    """What else points at these monitoring readings (apart from the lots they name and each other): corrective actions, approvals and so on."""
    used: list[str] = []
    target = TemperatureReading.__table__
    for table in Base.metadata.tables.values():
        if table.name == "reading_lot":
            continue
        for fk in table.foreign_keys:
            if fk.column.table is not target or fk.column.name != "id":
                continue
            stmt = select(table.c[next(iter(table.primary_key.columns)).name]).where(fk.parent.in_(reading_ids))
            rows = set(db.scalars(stmt))
            if table is target:
                rows -= reading_ids  # readings that are going too (a time out pointing at its time in)
            if rows:
                used.append(table.name.replace("_", " "))
    return list(dict.fromkeys(used))


@router.post("/{lot_id}/erase")
def erase_lot(lot_id: int, body: EraseIn, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    """A manager permanently deletes a received lot with everything made from it: its portions, their history and links, and the defrosting log entries made from them.
    Refused when something else depends on it (a cooking or cooling check that used it, a corrective action). The deletion itself is kept in the audit log."""
    lot = _get(db, user, lot_id)
    if lot.kind != "received":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a received lot can be deleted; it takes its portions with it")
    if body.confirm_code.strip().upper() != lot.code.upper():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Type the lot code exactly to confirm")
    family = [lot, *descendants(db, lot.id)]
    for member in family:
        check_location(user, db, member.location_id)  # a portion issued to an outlet outside the user's locations is not theirs to delete
    ids = {x.id for x in family}
    for member in family:
        outside = db.scalar(select(Lot.code).join(LotLink, LotLink.parent_id == Lot.id).where(LotLink.child_id == member.id, LotLink.parent_id.not_in(ids)).limit(1))
        if outside:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{member.code} is a mix that also has {outside} in it, so this lot cannot be deleted. Undo the mix first")
    readings = set(db.scalars(select(ReadingLot.reading_id).where(ReadingLot.lot_id.in_(ids))))
    if readings:
        shared = db.scalar(select(func.count()).select_from(ReadingLot).where(ReadingLot.reading_id.in_(readings), ReadingLot.lot_id.not_in(ids)))
        if shared:
            raise HTTPException(status.HTTP_409_CONFLICT, "A monitoring check also used another lot, so these lots cannot be deleted. Discard them instead")
        used = _readings_blockers(db, readings)
        if used:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Monitoring records made from these lots are used by {', '.join(used)}, so they cannot be deleted. Discard the lots instead")
    for member in family:
        used = blockers(db, member, frozenset({"lot_event", "lot_link", "reading_lot"}))
        if used:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{member.code} is used by {', '.join(used)}, so it cannot be deleted. Discard it instead")
    codes = [x.code for x in family]
    db.execute(delete(ReadingLot).where(ReadingLot.lot_id.in_(ids)))
    if readings:
        db.execute(delete(TemperatureReading).where(TemperatureReading.id.in_(readings)))
    db.execute(delete(LotEvent).where(LotEvent.lot_id.in_(ids)))
    db.execute(delete(LotLink).where(or_(LotLink.parent_id.in_(ids), LotLink.child_id.in_(ids))))
    for member in sorted(family, key=lambda x: x.id, reverse=True):
        db.delete(member)
    audit(db, user, "lot.erase", "lot", lot.id, {"code": lot.code, "lots": codes, "monitoring_records": len(readings)}, {"reason": _clean(body.reason)})
    db.commit()
    return {"deleted": codes, "monitoring_records": len(readings)}


class UseSomeIn(BaseModel):
    packs: int = Field(ge=1, le=100000)
    note: str | None = Field(default=None, max_length=200)


@router.post("/{lot_id}/use")
def use_some(lot_id: int, body: UseSomeIn, user: User = Depends(any_of("lot.split", "lot.manage")), db: Session = Depends(get_db)):
    """Some packs of a portion lot are used up: the count of packs left goes down and the lot is marked used up when none are left."""
    lot = _get(db, user, lot_id)
    if lot.kind != "portion" or not lot.pack_count:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a portion lot with a pack count can be used a few packs at a time")
    if lot.status != "active":
        raise HTTPException(status.HTTP_409_CONFLICT, f"{lot.code} is {lot.status.replace('_', ' ')}, so packs cannot be taken from it")
    now = timeutil.utc_now()
    left = lot.pack_count - (lot.packs_used or 0)
    if body.packs > left:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Only {left} pack{'' if left == 1 else 's'} left of {lot.code}")
    lot.packs_used = (lot.packs_used or 0) + body.packs
    now_left = lot.pack_count - lot.packs_used
    note = _clean(body.note)
    db.add(LotEvent(lot_id=lot.id, kind="used", detail=f"Used {body.packs} of {left} pack{'' if left == 1 else 's'} left ({now_left} left)" + (f": {note}" if note else ""), user_id=user.id, at=now))
    if now_left == 0:
        lot.status = "used_up"
        db.add(LotEvent(lot_id=lot.id, kind="status", detail="active to used up: no packs left", user_id=user.id, at=now))
    audit(db, user, "lot.use", "lot", lot.id, {"packs_left": left}, {"used": body.packs, "packs_left": now_left, "note": note})
    db.commit()
    return _lot(lot, _maps(db), now)


@router.post("/{lot_id}/status")
def set_status(lot_id: int, body: StatusIn, user: User = Depends(any_of("lot.split", "lot.manage")), db: Session = Depends(get_db)):
    """Used up or discarded by the butcher or a manager; hold, release and reopening are for managers."""
    lot = _get(db, user, lot_id)
    manager = "lot.manage" in permissions_of(user)
    ordinary = body.status in ("used_up", "discarded") and lot.status == "active"
    if not (manager or ordinary):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a manager can hold, release or reopen a lot")
    note = _clean(body.note)
    if body.status in ("discarded", "on_hold") and (note is None or len(note) < 3):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Say why in a few words")
    now = timeutil.utc_now()
    if body.status == lot.status:
        return _lot(lot, _maps(db), now)
    before = lot.status
    lot.status = body.status
    db.add(LotEvent(lot_id=lot.id, kind="status", detail=f"{before.replace('_', ' ')} to {body.status.replace('_', ' ')}" + (f": {note}" if note else ""),
                    user_id=user.id, at=now))
    audit(db, user, "lot.status", "lot", lot.id, {"status": before}, {"status": body.status, "note": note})
    db.commit()
    return _lot(lot, _maps(db), now)


def _uses(db: Session, lot_ids: list[int], maps: dict, codes: dict[int, str]) -> list[dict]:
    if not lot_ids:
        return []
    rows = db.execute(select(TemperatureReading, Equipment, ReadingLot.lot_id).join(ReadingLot, ReadingLot.reading_id == TemperatureReading.id)
                      .join(Equipment, Equipment.id == TemperatureReading.equipment_id).where(ReadingLot.lot_id.in_(lot_ids))
                      .order_by(TemperatureReading.recorded_at, TemperatureReading.id)).all()
    return [{"reading_id": r.id, "lot_id": lot_id, "lot_code": codes[lot_id], "at": iso(r.recorded_at), "equipment": eq.name, "equipment_kind": eq.kind, "stage": r.stage,
             "display": describe(r), "passed": r.passed, "by": maps["user"].get(r.recorded_by), "rejected": r.rejected_at is not None,
             "tz": maps["tz"].get(r.location_id)} for r, eq, lot_id in rows]


EVENT_TITLES = {"split": "Split", "thaw": "Defrosting started", "defrosted": "Defrosting finished", "defrost_check": "Defrost checked", "status": "Status changed", "issue": "Issued to outlet", "used": "Packs used", "undo": "Defrost undone", "refreeze": "Frozen again", "mix": "Used in a mix"}


def _timeline(db: Session, family: list[Lot], uses: list[dict], maps: dict) -> list[dict]:
    """Everything that happened to a lot and the lots around it, oldest first."""
    items = []
    mixes: dict[int, list[str]] = {}
    for child_id, code, put_in, unit in db.execute(select(LotLink.child_id, Lot.code, LotLink.qty, LotLink.unit).join(Lot, Lot.id == LotLink.parent_id).where(LotLink.child_id.in_([x.id for x in family])).order_by(Lot.id)):
        mixes.setdefault(child_id, []).append(f"{code} {_amount(put_in, unit)}".strip())
    for x in family:
        if len(mixes.get(x.id, [])) > 1:
            detail = f"{x.pack_count} x {x.pack_description}" + (f", total {_amount(x.qty, x.unit)}" if x.qty is not None and x.unit else "") + f". Made from {', '.join(mixes[x.id])}"
            items.append({"at": iso(x.created_at), "kind": x.kind, "title": "Made in a mix", "detail": detail, "lot_code": x.code, "by": maps["user"].get(x.created_by), "tone": "neutral"})
            continue
        if x.kind == "received":
            title = "Received"
            detail = f"{maps['item'].get(x.food_item_id)} from {maps['supplier'].get(x.supplier_id) or 'unknown supplier'}, supplier lot {x.supplier_lot or '-'}"
        else:
            title, detail = "Portioned", f"{x.pack_count} x {x.pack_description}"
            if x.qty is not None and x.unit:
                detail += f", total {float(x.qty):g} {x.unit}"
            if x.waste_qty:
                detail += f", waste {float(x.waste_qty):g} {x.unit}"
        items.append({"at": iso(x.created_at), "kind": x.kind, "title": title, "detail": detail, "lot_code": x.code, "by": maps["user"].get(x.created_by), "tone": "neutral"})
    codes = {x.id: x.code for x in family}
    for e in db.scalars(select(LotEvent).where(LotEvent.lot_id.in_(codes)).order_by(LotEvent.id)):
        items.append({"at": iso(e.at), "kind": e.kind, "title": EVENT_TITLES.get(e.kind, e.kind.capitalize()), "detail": e.detail, "lot_code": codes[e.lot_id],
                      "by": maps["user"].get(e.user_id), "tone": "neutral"})
    for u in uses:
        items.append({"at": u["at"], "kind": "check", "title": u["stage"], "detail": f"{u['equipment']}: {u['display']}" + (" (rejected)" if u["rejected"] else ""),
                      "lot_code": u["lot_code"], "by": u["by"], "tone": "neutral" if u["rejected"] else "ok" if u["passed"] else "critical",
                      "folded": u["equipment_kind"] == "Defrosting"})  # the lot's own defrost entries already say the same, so the page folds these away
    order = {"received": 0, "thaw": 1, "defrost_check": 2, "defrosted": 2, "split": 3, "portion": 4}  # when two things share a moment, they run in the order the food went through them
    return sorted(items, key=lambda i: (_moment(i["at"]), order.get(i["kind"], 5)))


def edit_block(db: Session, lot: Lot) -> str | None:
    """Why a received lot can no longer be corrected, or None while it still may: it stops at the portioning stage or once a check has used it."""
    if lot.kind != "received":
        return "Only a delivery can be corrected. Portion lots follow their delivery"
    if lot.status not in ("active", "on_hold"):
        return f"This lot is {lot.status.replace('_', ' ')}, so it can no longer be corrected"
    if db.scalar(select(func.count()).select_from(LotLink).where(LotLink.parent_id == lot.id)):
        return "This lot has already been portioned, so it can no longer be corrected"
    if db.scalar(select(func.count()).select_from(ReadingLot).where(ReadingLot.lot_id == lot.id)):
        return "A monitoring check has already used this lot, so it can no longer be corrected"
    return None


def _trace(db: Session, lot: Lot) -> dict:
    now = timeutil.utc_now()
    maps = _maps(db)
    back, forward = ancestors(db, lot.id), descendants(db, lot.id)
    codes = {x.id: x.code for x in [lot, *back, *forward]}
    uses_back, uses_forward = _uses(db, [x.id for x in back], maps, codes), _uses(db, [lot.id, *[x.id for x in forward]], maps, codes)
    blocked = edit_block(db, lot)
    whole = family_of(db, lot)  # every lot joined to this one by cuts and mixes, siblings and the other sources of a mix included, for the tree on the lot page
    ids = [x.id for x in whole]
    has_parent = set(db.scalars(select(LotLink.child_id).where(LotLink.child_id.in_(ids))))
    roots = [x.id for x in whole if x.id not in has_parent]
    family = {"root_id": roots[0] if roots else lot.id, "roots": roots, "lots": [_lot(x, maps, now) for x in whole],
              "links": [[a, b] for a, b in db.execute(select(LotLink.parent_id, LotLink.child_id).where(LotLink.child_id.in_(ids)))],
              "amounts": [{"parent": a, "child": b, "qty": float(q), "unit": u} for a, b, q, u in db.execute(select(LotLink.parent_id, LotLink.child_id, LotLink.qty, LotLink.unit).where(LotLink.child_id.in_(ids), LotLink.qty.is_not(None)))]}
    mixed = [{"lot_id": x.id, "code": x.code, "qty": float(q), "unit": u} for x, q, u in db.execute(select(Lot, LotLink.qty, LotLink.unit).join(LotLink, LotLink.parent_id == Lot.id).where(LotLink.child_id == lot.id, LotLink.qty.is_not(None)).order_by(Lot.id))] if parent_count(db, lot.id) > 1 else None
    return {"family": family, "lot": _lot(lot, maps, now), "can_edit": blocked is None, "edit_blocked": blocked, "portion_edit_blocked": portion_edit_block(db, lot) if lot.kind == "portion" else None,
            "refreeze_blocked": ((usable(lot, timeutil.utc_now()) or None) if lot.condition == "thawed" else "Not defrosted"), "undo_defrost_part": _cut_from(db, lot) is not None, "undo_cut_blocked": _undo_cut_blocked(db, lot), "mix_sources": mixed, "undo_mix_blocked": _undo_mix_blocked(db, lot) if mixed else "This lot is not a mix", "undo_defrost_blocked": (_defrost_used(db, lot) if lot.condition == "thawed" else "Not defrosted"),
            "defrost": {"limits": defrost_limits(db, lot.location_id), "finished_at": iso(db.scalar(select(LotEvent.at).where(LotEvent.lot_id == lot.id, LotEvent.kind == "defrosted", LotEvent.at >= (lot.thawed_at or datetime.min)).order_by(LotEvent.at.desc()).limit(1))), "count": _defrost_count(db, lot)}, "balance": balance(db, lot), "back": [_lot(x, maps, now) for x in back], "forward": [_lot(x, maps, now) for x in forward],
            "uses_back": uses_back, "uses_forward": uses_forward, "timeline": _timeline(db, [*back, lot, *forward], [*uses_back, *uses_forward], maps),
            "events": [{"kind": e.kind, "detail": e.detail, "by": maps["user"].get(e.user_id), "at": iso(e.at)}
                       for e in db.scalars(select(LotEvent).where(LotEvent.lot_id == lot.id).order_by(LotEvent.id))]}


@router.get("/{lot_id}")
def lot_detail(lot_id: int, user: User = Depends(require("lot.view")), db: Session = Depends(get_db)):
    """The lot, where it came from, what was made from it, the checks that used it and its history."""
    return {**_trace(db, _get(db, user, lot_id)), "delivery_locked": _delivery_locked(db, user)}


def _moment(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text.rstrip("Z")) if text else None


def _chain(traced: dict, tz_of: dict[int, str], default_tz: str) -> list[dict]:
    """The main steps of a lot's life in order, for the flow chart at the head of the trace report: bought, received, defrosted, portioned, checked, held."""
    codes = {x["code"]: tz_of.get(x["location_id"], default_tz) for x in [traced["lot"], *traced["back"], *traced["forward"]]}
    root = next((x for x in [*reversed(traced["back"]), traced["lot"]] if x["kind"] == "received"), traced["lot"])
    steps = []
    if root.get("supplier"):
        dates = ", ".join(x for x in (f"produced {_day(date.fromisoformat(root['produced_on']))}" if root.get("produced_on") else "",
                                      f"expiry {_day(date.fromisoformat(root['expiry_on']))}" if root.get("expiry_on") else "") if x)
        steps.append({"name": f"Bought from {root['supplier']}" + (f" ({dates})" if dates else "")})
    for item in traced["timeline"]:
        when = timeutil.local_text(_moment(item["at"]), codes.get(item["lot_code"], default_tz))
        kind = item["kind"]
        if kind == "received":
            steps.append({"name": f"Received {item['lot_code']}, {when}"})
        elif kind == "thaw":
            steps.append({"name": f"Defrosted {item['lot_code']}, {when}"})
        elif kind == "defrosted":
            steps.append({"name": f"Defrosting finished {item['lot_code']}, {when}"})
        elif kind == "split":
            made = item["detail"].removeprefix("Split into ").split(", ")
            steps.append({"name": f"Portioned {item['lot_code']} into {len(made)} lot{'s' if len(made) != 1 else ''}, {when}"})
        elif kind == "check":
            steps.append({"name": f"{item['title']} on {item['lot_code']}, {when}", **({"control": "FAIL"} if item["tone"] == "critical" else {})})
        elif kind == "status" and item["detail"].startswith("Held"):
            steps.append({"name": f"Put on hold {item['lot_code']}, {when}"})
    return steps[:60]


@router.get("/{lot_id}/trace/export")
def export_trace(lot_id: int, user: User = Depends(require("lot.view")), db: Session = Depends(get_db)):
    """A printable trace of one lot, back to the supplier and forward to every cooking record."""
    lot = _get(db, user, lot_id)
    traced = _trace(db, lot)
    identity = report_identity(db)
    now = timeutil.utc_now()
    tz = identity["timezone"]
    employee = user.employee
    zones = {i: z for i, z in db.execute(select(Location.id, Location.timezone))}

    def lot_row(x: dict) -> dict:
        zone = zones[x["location_id"]]
        return {"code": x["code"], "item": x["item"], "type": "Portions" if x["kind"] == "portion" else "Delivery", "supplier": x["supplier"] or "",
                "supplier_lot": x["supplier_lot"] or "", "produced": _day(date.fromisoformat(x["produced_on"])) if x["produced_on"] else "",
                "expiry": _day(date.fromisoformat(x["expiry_on"])) if x["expiry_on"] else "", "created": timeutil.local_text(_moment(x["created_at"]), zone),
                "use_by": timeutil.local_text(_moment(x["use_by"]), zone), "status": x["status"].replace("_", " "), "location": x["location"] or ""}

    lot_columns = [("code", "Lot"), ("item", "Item"), ("type", "Type"), ("supplier", "Supplier"), ("supplier_lot", "Supplier lot"), ("produced", "Produced"),
                   ("expiry", "Expiry"), ("created", "Received or portioned"), ("use_by", "Use by"), ("status", "Status"), ("location", "Location")]
    use_columns = [("when", "When"), ("lot", "Lot"), ("equipment", "Monitoring point"), ("stage", "Check"), ("value", "Recorded"), ("result", "Result"), ("by", "By")]

    def use_row(u: dict) -> dict:
        return {"when": timeutil.local_text(_moment(u["at"]), u["tz"] or tz), "lot": u["lot_code"], "equipment": u["equipment"], "stage": u["stage"],
                "value": u["display"], "result": "PASS" if u["passed"] else "FAIL", "by": u["by"] or ""}

    chain = _chain(traced, {i: z for i, z in zones.items()}, tz)
    steps_table = [{"when": timeutil.local_text(_moment(t["at"]), zones.get(next((x["location_id"] for x in [traced["lot"], *traced["back"], *traced["forward"]] if x["code"] == t["lot_code"]), 0), tz)),
                    "step": t["title"], "lot": t["lot_code"], "what": t["detail"], "by": t["by"] or ""} for t in traced["timeline"]]
    groups = [{"title": "Chain of events: from the supplier to the plate", "meta": [], "columns": [("name", "Step")], "rows": [], "totals": [], "flow": chain,
               "flow_note": "Each box is one step in the order it happened. A red FAIL marks a check that did not pass.", "empty": "Nothing recorded yet"},
              {"title": "Every event in order", "meta": [], "columns": [("when", "When"), ("step", "Step"), ("lot", "Lot"), ("what", "What happened"), ("by", "By")],
               "rows": steps_table, "totals": [("Events", str(len(steps_table)))]},
              {"title": f"Lot {lot.code}", "meta": [], "columns": lot_columns, "rows": [lot_row(traced["lot"])], "totals": []},
              {"title": "Came from (back to the supplier)", "meta": [], "columns": lot_columns, "rows": [lot_row(x) for x in traced["back"]], "totals": [],
               "empty": "Nothing before it: this lot came straight from the supplier"},
              {"title": "Checks recorded on the lots it came from", "meta": [], "columns": use_columns, "rows": [use_row(u) for u in traced["uses_back"]], "totals": [], "empty": "No checks were recorded on those lots"},
              {"title": "Made from this lot (forward)", "meta": [], "columns": lot_columns, "rows": [lot_row(x) for x in traced["forward"]],
               "totals": [("Portion lots", str(len(traced["forward"])))], "empty": "Nothing has been made from this lot yet"},
              {"title": "Checks recorded on this lot and what was made from it, including cooking", "meta": [], "columns": use_columns,
               "rows": [use_row(u) for u in traced["uses_forward"]], "totals": [("Records", str(len(traced["uses_forward"])))],
               "empty": "No cooking or other check has used this lot yet"}]
    doc = {"title": f"Food trace - {lot.code}", "period": {"label": f"Traced {stamp(now, tz)}"}, "locations": [traced["lot"]["location"] or ""],
           "prepared_by": employee.full_name if employee else user.email, "prepared_position": employee.job_title if employee else (user.role.label or user.role.name),
           "generated_at": stamp(now, tz), "organization": identity, "groups": groups}
    audit(db, user, "lot.trace_export", "lot", lot.id, None, {"code": lot.code})
    db.commit()
    return Response(exporters.record_to_pdf(doc), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="trace-{lot.code}.pdf"'})


def _recall_doc(db: Session, user: User, lot: Lot) -> dict:
    now = timeutil.utc_now()
    identity = report_identity(db)
    employee = user.employee
    groups = lot_groups(db, lot, scoped_locations(user, db))[0]
    return {"kind": "recall", "title": f"Lot Recall Trace - {lot.code}", "period": {"from": now.date().isoformat(), "to": now.date().isoformat(), "label": f"Traced {stamp(now, identity['timezone'])}"},
            "locations": [db.get(Location, lot.location_id).name], "prepared_by": employee.full_name if employee else user.email,
            "prepared_position": employee.job_title if employee else (user.role.label or user.role.name), "generated_at": stamp(now, identity["timezone"]),
            "organization": identity, "groups": groups}


@router.get("/{lot_id}/recall")
def recall(lot_id: int, user: User = Depends(require("lot.view")), db: Session = Depends(get_db)):
    """The recall trace of one lot: where it came from, where it went, the checks that named it and what is left."""
    return _recall_doc(db, user, _get(db, user, lot_id))


@router.get("/{lot_id}/recall/export")
def export_recall(lot_id: int, fmt: Literal["pdf", "xlsx", "csv"] = "pdf", user: User = Depends(require("lot.view")), db: Session = Depends(get_db)):
    lot = _get(db, user, lot_id)
    doc = _recall_doc(db, user, lot)
    audit(db, user, "lot.recall_export", "lot", lot.id, None, {"code": lot.code, "format": fmt})
    db.commit()
    render = {"pdf": exporters.record_to_pdf, "xlsx": exporters.record_to_xlsx, "csv": exporters.record_to_csv}[fmt]
    media = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "csv": "text/csv"}[fmt]
    return Response(render(doc), media_type=media, headers={"Content-Disposition": f'attachment; filename="recall-{lot.code}.{fmt}"'})


@router.delete("/food-items/{item_id}")
def delete_food_item(item_id: int, user: User = Depends(require("lot.manage")), db: Session = Depends(get_db)):
    item = db.get(FoodItem, item_id)
    if not item:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Food item not found")
    before = {"name": item.name, "food_group": item.food_group}
    delete_if_unused(db, item, item.name)
    audit(db, user, "lot.food_item_delete", "food_item", item_id, before, None)
    db.commit()
    return {"deleted": item_id}
