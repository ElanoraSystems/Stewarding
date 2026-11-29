from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import check_location, require, scoped_locations
from ..models import Capa, Location, PestLog, User
from ..permissions import MANAGER, SUPERVISOR
from ..services import capa as capa_svc
from ..services.notify import notify, recipients
from ..services.pest import PESTS
from ..services.reference import user_names

router = APIRouter(prefix="/api/pest", tags=["pest"])
Pest = Literal["rodent", "cockroach", "flies", "ants", "birds", "stored_product", "other", "none"]


class PestIn(BaseModel):
    location_id: int
    kind: Literal["visit", "sighting"]
    logged_on: date | None = None
    pest: Pest
    area: str = Field(min_length=2, max_length=120)
    details: str = Field(default="", max_length=2000)
    action: str = Field(default="", max_length=2000)
    contractor: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def _agree(self):
        if self.kind == "sighting" and (self.pest == "none" or len(self.details.strip()) < 5):
            raise ValueError("Say what was seen and where")
        if self.kind == "visit" and len(self.contractor.strip()) < 2:
            raise ValueError("Give the name of the pest-control company")
        return self


def shown(log: PestLog, names: dict[int, str], places: dict[int, str], capas: dict[int, str]) -> dict:
    return {"id": log.id, "location_id": log.location_id, "location": places.get(log.location_id, ""), "logged_on": log.logged_on.isoformat(), "kind": log.kind,
            "pest": log.pest, "pest_label": PESTS[log.pest], "area": log.area, "details": log.details, "action": log.action, "contractor": log.contractor,
            "capa": capas.get(log.capa_id) if log.capa_id else None, "capa_id": log.capa_id, "recorded_by": names.get(log.recorded_by, ""), "recorded_at": log.recorded_at.isoformat()}


def _capas(db: Session, logs: list[PestLog]) -> dict[int, str]:
    ids = {log.capa_id for log in logs if log.capa_id}
    return {c.id: capa_svc.number(c) for c in db.scalars(select(Capa).where(Capa.id.in_(ids)))} if ids else {}


@router.get("")
def list_logs(location_id: int | None = None, kind: str | None = None, user: User = Depends(require("checklist.view")), db: Session = Depends(get_db)):
    stmt = select(PestLog)
    allowed = scoped_locations(user, db)
    if location_id is not None:
        check_location(user, db, location_id)
        stmt = stmt.where(PestLog.location_id == location_id)
    elif allowed is not None:
        stmt = stmt.where(PestLog.location_id.in_(allowed))
    if kind:
        stmt = stmt.where(PestLog.kind == kind)
    logs = list(db.scalars(stmt.order_by(PestLog.logged_on.desc(), PestLog.id.desc()).limit(300)))
    places = {loc.id: loc.name for loc in db.scalars(select(Location))}
    names, capas = user_names(db), _capas(db, logs)
    return [shown(log, names, places, capas) for log in logs]


@router.post("", status_code=201)
def record(body: PestIn, user: User = Depends(require("checklist.complete")), db: Session = Depends(get_db)):
    """Anyone who can complete checklist tasks can report a sighting; a sighting opens a CAPA so someone finds the cause and stops it coming back."""
    check_location(user, db, body.location_id)
    now = timeutil.utc_now()
    day = body.logged_on or now.date()
    if day > now.date() + timedelta(days=1):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The date cannot be in the future")
    log = PestLog(**body.model_dump(exclude={"logged_on"}), logged_on=day, recorded_by=user.id, recorded_at=now)
    db.add(log)
    db.flush()
    if log.kind == "sighting":
        capa = Capa(source="pest", title=f"{PESTS[log.pest]} sighted: {log.area}", description=log.details, location_id=log.location_id, severity="high", raised_by=user.id,
                    raised_at=now, due_date=capa_svc.due_in(db, log.location_id, now, 3), correction=log.action.strip())
        db.add(capa)
        db.flush()
        log.capa_id = capa.id
        notify(db, recipients(db, log.location_id, MANAGER, SUPERVISOR), "capa_opened", f"{capa_svc.number(capa)} opened: {capa.title}", key=f"capa:{capa.id}",
               body="Find where they are getting in and what stops it happening again.", priority="high", location_id=log.location_id, link=f"/capa?open={capa.id}")
    audit(db, user, "pest.record", "pest_log", log.id, None, {"kind": log.kind, "pest": log.pest, "area": log.area})
    db.commit()
    return shown(log, user_names(db), {loc.id: loc.name for loc in db.scalars(select(Location))}, _capas(db, [log]))
