"""The pest-control log as a record: contractor visits and sightings, with the CAPA a sighting opened."""
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Capa, Location, PestLog
from .capa import number
from .reference import user_names

PESTS = {"rodent": "Rodent", "cockroach": "Cockroach", "flies": "Flies", "ants": "Ants", "birds": "Birds", "stored_product": "Stored-product insects", "other": "Other", "none": "Nothing found"}


def groups(db: Session, locations: list[Location], day_from: date, day_to: date) -> list[dict]:
    names, out = user_names(db), []
    for loc in locations:
        rows = []
        for log in db.scalars(select(PestLog).where(PestLog.location_id == loc.id, PestLog.logged_on >= day_from, PestLog.logged_on <= day_to).order_by(PestLog.logged_on, PestLog.id)):
            capa = db.get(Capa, log.capa_id) if log.capa_id else None
            rows.append({"date": log.logged_on.strftime("%d %b %Y"), "kind": "Contractor visit" if log.kind == "visit" else "Sighting", "pest": PESTS[log.pest], "area": log.area,
                         "details": log.details, "action": log.action, "contractor": log.contractor, "by": names.get(log.recorded_by, ""),
                         "capa": f"{number(capa)} ({capa.status.replace('_', ' ')})" if capa else "", "_tone": {"kind": "bad"} if log.kind == "sighting" else {}})
        sightings = sum(1 for r in rows if r["kind"] == "Sighting")
        out.append({"title": f"{loc.name} - Pest control log", "meta": [("Location", loc.name)],
                    "columns": [("date", "Date"), ("kind", "Type"), ("pest", "Pest"), ("area", "Area"), ("details", "What was seen or found"), ("action", "Action taken or advised"),
                                ("contractor", "Contractor"), ("by", "Recorded by"), ("capa", "CAPA")],
                    "rows": rows, "totals": [("Entries", len(rows)), ("Sightings", sightings), ("Contractor visits", len(rows) - sightings)]})
    return out
