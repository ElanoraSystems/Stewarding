from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import check_location, require, scoped_locations
from ..models import Capa, Location, TemperatureReading, User
from ..services import capa as svc
from ..services.notify import notify, recipients
from ..permissions import MANAGER, SUPERVISOR
from ..services.reference import user_names

router = APIRouter(prefix="/api/capa", tags=["capa"])
Source = Literal["monitoring", "checklist", "complaint", "audit", "delivery", "pest", "hygiene", "recall", "other"]
Severity = Literal["low", "medium", "high", "critical"]


class CapaIn(BaseModel):
    source: Source
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=2000)
    location_id: int
    severity: Severity = "medium"
    owner_id: int | None = None
    due_date: date | None = None


class CapaEdit(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    severity: Severity | None = None
    owner_id: int | None = None
    due_date: date | None = None
    correction: str | None = Field(default=None, max_length=2000)
    root_cause: str | None = Field(default=None, max_length=2000)
    corrective: str | None = Field(default=None, max_length=2000)
    preventive: str | None = Field(default=None, max_length=2000)


class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    note: str = Field(min_length=5, max_length=300)


class Reason(BaseModel):
    reason: str = Field(min_length=5, max_length=300)


def _readings(db: Session, capas: list[Capa]) -> dict[int, TemperatureReading]:
    ids = {rid for c in capas for rid in (c.reading_ids or [])}
    return {r.id: r for r in db.scalars(select(TemperatureReading).where(TemperatureReading.id.in_(ids)))} if ids else {}


def _shown(db: Session, capa: Capa) -> dict:
    places = {loc.id: loc.name for loc in db.scalars(select(Location))}
    return svc.serialize(capa, user_names(db), places, svc.today_at(svc.zones(db), capa.location_id, timeutil.utc_now()), _readings(db, [capa]))


def _get(db: Session, user: User, capa_id: int) -> Capa:
    capa = db.get(Capa, capa_id)
    if not capa:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "CAPA not found")
    if capa.location_id:
        check_location(user, db, capa.location_id)
    return capa


def _check_owner(db: Session, owner_id: int | None) -> None:
    if owner_id is not None and owner_id not in {p["id"] for p in svc.people(db)}:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The owner must be someone who can review monitoring")


@router.get("")
def list_capas(status_filter: str | None = None, location_id: int | None = None, source: str | None = None, overdue: bool = False,
               user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    stmt = select(Capa)
    allowed = scoped_locations(user, db)
    if location_id is not None:
        check_location(user, db, location_id)
        stmt = stmt.where(Capa.location_id == location_id)
    elif allowed is not None:
        stmt = stmt.where(Capa.location_id.in_(allowed))
    if source:
        stmt = stmt.where(Capa.source == source)
    places, names, zone_of, now = {loc.id: loc.name for loc in db.scalars(select(Location))}, user_names(db), svc.zones(db), timeutil.utc_now()
    capas = list(db.scalars(stmt.order_by(Capa.id.desc())))
    readings = _readings(db, capas)
    items = [svc.serialize(c, names, places, svc.today_at(zone_of, c.location_id, now), readings) for c in capas]
    counts = {key: sum(1 for i in items if i["status"] == key) for key in svc.STATUS_LABEL}
    counts["overdue"] = sum(1 for i in items if i["overdue"])
    if status_filter:
        items = [i for i in items if i["status"] == status_filter]
    if overdue:
        items = [i for i in items if i["overdue"]]
    return {"items": items, "counts": counts}


@router.get("/people")
def owners(user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    return svc.people(db)


@router.post("", status_code=201)
def raise_capa(body: CapaIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    check_location(user, db, body.location_id)
    _check_owner(db, body.owner_id)
    capa = Capa(**body.model_dump(), raised_by=user.id, raised_at=timeutil.utc_now())
    db.add(capa)
    db.flush()
    audit(db, user, "capa.raise", "capa", capa.id, None, {"title": capa.title, "source": capa.source})
    if body.owner_id and body.owner_id != user.id:
        notify(db, [body.owner_id], "capa_assigned", f"{svc.number(capa)} assigned to you: {capa.title}", key=f"capa_own:{capa.id}:{body.owner_id}", location_id=capa.location_id, link=f"/capa?open={capa.id}")
    db.commit()
    return _shown(db, capa)


@router.get("/{capa_id}")
def get_capa(capa_id: int, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    return _shown(db, _get(db, user, capa_id))


@router.put("/{capa_id}")
def edit_capa(capa_id: int, body: CapaEdit, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    capa = _get(db, user, capa_id)
    if capa.status not in ("open", "in_progress"):
        raise HTTPException(status.HTTP_409_CONFLICT, "This CAPA is " + {"awaiting_check": "with the checker", "closed": "closed", "void": "voided"}[capa.status] + " and can no longer be edited")
    changes = body.model_dump(exclude_unset=True)
    if "owner_id" in changes:
        _check_owner(db, changes["owner_id"])
    before = {k: getattr(capa, k) for k in changes}
    for key, value in changes.items():
        setattr(capa, key, value if value is not None or key in ("owner_id", "due_date") else getattr(capa, key))
    if capa.status == "open":
        capa.status = "in_progress"
    audit(db, user, "capa.edit", "capa", capa.id, {k: str(v) for k, v in before.items()}, {k: str(v) for k, v in changes.items()})
    if changes.get("owner_id") and changes["owner_id"] != user.id and before.get("owner_id") != changes["owner_id"]:
        notify(db, [changes["owner_id"]], "capa_assigned", f"{svc.number(capa)} assigned to you: {capa.title}", key=f"capa_own:{capa.id}:{changes['owner_id']}", location_id=capa.location_id, link=f"/capa?open={capa.id}")
    db.commit()
    return _shown(db, capa)


@router.post("/{capa_id}/submit")
def submit(capa_id: int, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """The work is written up and goes to someone else to check."""
    capa = _get(db, user, capa_id)
    if capa.status not in ("open", "in_progress"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an open CAPA can be sent for checking")
    missing = [svc.WORK_LABEL[k] for k in svc.WORK if len((getattr(capa, k) or "").strip()) < 5]
    if missing:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Write these before sending it for checking: " + ", ".join(missing))
    capa.owner_id = capa.owner_id or user.id
    capa.status, capa.submitted_by, capa.submitted_at, capa.verification_note = "awaiting_check", user.id, timeutil.utc_now(), None
    svc.log(capa, user.id, "Sent for checking", None, capa.submitted_at)
    audit(db, user, "capa.submit", "capa", capa.id, None, None)
    notify(db, [i for i in recipients(db, capa.location_id, SUPERVISOR, MANAGER) if i not in (user.id, capa.owner_id)], "capa_check", f"{svc.number(capa)} needs checking: {capa.title}",
           key=f"capa_check:{capa.id}:{capa.submitted_at:%Y%m%d%H%M%S}", priority="high", location_id=capa.location_id, link=f"/capa?open={capa.id}")
    db.commit()
    return _shown(db, capa)


@router.post("/{capa_id}/verify")
def verify(capa_id: int, body: Decision, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """Someone who did not do the work checks that it worked: it closes, or goes back with the reason."""
    capa = _get(db, user, capa_id)
    if capa.status != "awaiting_check":
        raise HTTPException(status.HTTP_409_CONFLICT, "This CAPA is not waiting for a check")
    if user.id in (capa.owner_id, capa.submitted_by):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot check a CAPA you did the work on")
    now = timeutil.utc_now()
    capa.verified_by, capa.verified_at, capa.verification_note = user.id, now, body.note.strip()
    capa.status = "closed" if body.decision == "approve" else "in_progress"
    svc.log(capa, user.id, "Closed: it worked" if body.decision == "approve" else "Sent back", body.note, now)
    audit(db, user, f"capa.{'close' if body.decision == 'approve' else 'reject'}", "capa", capa.id, None, {"note": body.note})
    if body.decision == "reject":
        notify(db, [i for i in {capa.owner_id, capa.submitted_by} if i], "capa_rejected", f"{svc.number(capa)} sent back: {capa.title}", key=f"capa_back:{capa.id}:{now:%Y%m%d%H%M%S}",
               body=body.note, priority="high", location_id=capa.location_id, link=f"/capa?open={capa.id}")
    db.commit()
    return _shown(db, capa)


@router.post("/{capa_id}/void")
def void(capa_id: int, body: Reason, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """A manager takes out a CAPA that was raised by mistake; it stays in the log with the reason, and a closed one cannot be voided."""
    if user.role.tier != MANAGER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a manager can mark a CAPA as raised in error")
    capa = _get(db, user, capa_id)
    if capa.status in ("closed", "void"):
        raise HTTPException(status.HTTP_409_CONFLICT, "This CAPA is already " + ("closed" if capa.status == "closed" else "voided"))
    capa.status, capa.verified_by, capa.verified_at, capa.verification_note = "void", user.id, timeutil.utc_now(), body.reason.strip()
    svc.log(capa, user.id, "Marked as raised in error", body.reason, capa.verified_at)
    audit(db, user, "capa.void", "capa", capa.id, None, {"reason": body.reason})
    db.commit()
    return _shown(db, capa)
