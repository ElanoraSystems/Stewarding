"""Certificates that expire, and illness exclusions."""
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import timeutil
from ..audit import audit
from ..db import get_db
from ..deps import require, scoped_locations
from ..models import ComplianceDoc, Employee, EmployeeLocation, StaffExclusion, Supplier, User
from ..permissions import MANAGER, SUPERVISOR
from ..services import documents as svc
from ..services.notify import notify, recipients
from ..services.reference import user_names
from ..services.settings import get_setting

router = APIRouter(prefix="/api/compliance", tags=["compliance"])
Subject = Literal["supplier", "staff"]


class DocIn(BaseModel):
    subject_type: Subject
    subject_id: int
    kind: str = Field(min_length=2, max_length=30)
    reference: str = Field(default="", max_length=120)
    issued_on: date | None = None
    expires_on: date | None = None
    notes: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def _agree(self):
        if self.kind not in svc.kinds_of(self.subject_type):
            raise ValueError("Unknown kind of document")
        if self.issued_on and self.expires_on and self.expires_on < self.issued_on:
            raise ValueError("It cannot expire before it was issued")
        return self


class ExclusionIn(BaseModel):
    employee_id: int
    symptoms: Literal["vomiting", "diarrhoea", "fever", "jaundice", "skin_infection", "other"]
    started_on: date | None = None
    note: str = Field(default="", max_length=300)


class ReturnIn(BaseModel):
    symptom_free_since: date
    note: str = Field(min_length=5, max_length=300)


def _staff_visible(db: Session, user: User) -> set[int] | None:
    """The employees this person may see: those at their outlets or tied to none; everyone for a manager."""
    allowed = scoped_locations(user, db)
    if allowed is None:
        return None
    placed = set(db.scalars(select(EmployeeLocation.employee_id).where(EmployeeLocation.location_id.in_(allowed))))
    free = set(db.scalars(select(Employee.id).where(~Employee.id.in_(select(EmployeeLocation.employee_id)))))
    return placed | free


@router.get("/people")
def people(user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    visible = _staff_visible(db, user)
    staff = [{"id": e.id, "name": e.full_name} for e in db.scalars(select(Employee).where(Employee.status == "active").order_by(Employee.full_name)) if visible is None or e.id in visible]
    return {"suppliers": [{"id": s.id, "name": s.name} for s in db.scalars(select(Supplier).where(Supplier.active.is_(True)).order_by(Supplier.name))], "staff": staff,
            "kinds": {"supplier": svc.SUPPLIER_KINDS, "staff": svc.STAFF_KINDS}, "symptoms": svc.SYMPTOMS}


@router.get("/docs")
def list_docs(subject_type: Subject | None = None, include_old: bool = False, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    names, today, warn = svc.subjects(db), timeutil.utc_now().date(), get_setting(db, "docs.warn_days")
    visible = _staff_visible(db, user)
    stmt = select(ComplianceDoc)
    if subject_type:
        stmt = stmt.where(ComplianceDoc.subject_type == subject_type)
    if not include_old:
        stmt = stmt.where(ComplianceDoc.active.is_(True))
    docs = [d for d in db.scalars(stmt) if not (d.subject_type == "staff" and visible is not None and d.subject_id not in visible)]
    docs.sort(key=lambda d: (not d.active, d.expires_on or date.max, d.id))
    items = [svc.serialize(d, names, today, warn) for d in docs]
    return {"items": items, "counts": {k: sum(1 for i in items if i["active"] and i["status"] == k) for k in ("expired", "due_soon", "ok", "no_expiry")}}


@router.post("/docs", status_code=201)
def add_doc(body: DocIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """Records a document; a new one of the same kind for the same supplier or person is a renewal and retires the old one."""
    pool = {s.id for s in db.scalars(select(Supplier))} if body.subject_type == "supplier" else {e.id for e in db.scalars(select(Employee))}
    if body.subject_id not in pool:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown supplier or employee")
    visible = _staff_visible(db, user)
    if body.subject_type == "staff" and visible is not None and body.subject_id not in visible:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That employee is not at your outlets")
    db.execute(update(ComplianceDoc).where(ComplianceDoc.subject_type == body.subject_type, ComplianceDoc.subject_id == body.subject_id, ComplianceDoc.kind == body.kind,
                                           ComplianceDoc.active.is_(True)).values(active=False))
    doc = ComplianceDoc(**body.model_dump(), recorded_by=user.id, recorded_at=timeutil.utc_now())
    db.add(doc)
    db.flush()
    audit(db, user, "compliance.doc_add", "compliance_doc", doc.id, None, {"subject": f"{body.subject_type}:{body.subject_id}", "kind": body.kind, "expires_on": str(body.expires_on)})
    db.commit()
    return svc.serialize(doc, svc.subjects(db), timeutil.utc_now().date(), get_setting(db, "docs.warn_days"))


@router.post("/docs/{doc_id}/retire")
def retire_doc(doc_id: int, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """Takes a document off the register, for one entered by mistake or no longer relevant; it stays in the audit log."""
    doc = db.get(ComplianceDoc, doc_id)
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    doc.active = False
    audit(db, user, "compliance.doc_retire", "compliance_doc", doc.id, None, None)
    db.commit()
    return svc.serialize(doc, svc.subjects(db), timeutil.utc_now().date(), get_setting(db, "docs.warn_days"))


def _exclusion(x: StaffExclusion, names: dict[int, str], who: dict[int, str], hours: int, now: datetime) -> dict:
    earliest = None
    if x.symptom_free_since and not x.cleared_on:
        earliest = datetime.combine(x.symptom_free_since, datetime.min.time()) + timedelta(hours=hours)
    return {"id": x.id, "employee_id": x.employee_id, "employee": names.get(x.employee_id, ""), "symptoms": x.symptoms, "symptoms_label": svc.SYMPTOMS.get(x.symptoms, x.symptoms),
            "started_on": x.started_on.isoformat(), "note": x.note, "recorded_by": who.get(x.recorded_by, ""), "symptom_free_since": x.symptom_free_since.isoformat() if x.symptom_free_since else None,
            "cleared_on": x.cleared_on.isoformat() if x.cleared_on else None, "cleared_by": who.get(x.cleared_by, "") if x.cleared_by else "", "clear_note": x.clear_note or "",
            "excluded": x.cleared_on is None}


@router.get("/exclusions")
def list_exclusions(user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    visible, hours, now = _staff_visible(db, user), get_setting(db, "health.clear_hours"), timeutil.utc_now()
    names, who = svc.subjects(db)[1], user_names(db)
    rows = [x for x in db.scalars(select(StaffExclusion).order_by(StaffExclusion.cleared_on.is_not(None), StaffExclusion.started_on.desc(), StaffExclusion.id.desc()).limit(200))
            if visible is None or x.employee_id in visible]
    return {"items": [_exclusion(x, names, who, hours, now) for x in rows], "clear_hours": hours}


@router.post("/exclusions", status_code=201)
def exclude(body: ExclusionIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    emp = db.get(Employee, body.employee_id)
    visible = _staff_visible(db, user)
    if not emp or (visible is not None and emp.id not in visible):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    if db.scalar(select(StaffExclusion.id).where(StaffExclusion.employee_id == emp.id, StaffExclusion.cleared_on.is_(None))):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{emp.full_name} is already excluded")
    now = timeutil.utc_now()
    x = StaffExclusion(employee_id=emp.id, symptoms=body.symptoms, started_on=body.started_on or now.date(), note=body.note.strip(), recorded_by=user.id, recorded_at=now)
    db.add(x)
    db.flush()
    place = db.scalar(select(EmployeeLocation.location_id).where(EmployeeLocation.employee_id == emp.id).order_by(EmployeeLocation.location_id))
    notify(db, [i for i in recipients(db, place, SUPERVISOR, MANAGER) if i != user.id], "staff_excluded", f"{emp.full_name} is excluded from food handling ({svc.SYMPTOMS[body.symptoms].lower()})",
           key=f"excl:{x.id}", priority="high", location_id=place, link="/compliance?tab=health")
    audit(db, user, "compliance.exclude", "staff_exclusion", x.id, None, {"employee_id": emp.id, "symptoms": body.symptoms})
    db.commit()
    return _exclusion(x, svc.subjects(db)[1], user_names(db), get_setting(db, "health.clear_hours"), now)


@router.post("/exclusions/{exclusion_id}/return")
def return_to_work(exclusion_id: int, body: ReturnIn, user: User = Depends(require("temp.review")), db: Session = Depends(get_db)):
    """Back to food work once symptom-free for the set number of hours (48 by default); the date they were last free of symptoms is recorded."""
    x = db.get(StaffExclusion, exclusion_id)
    if not x or x.cleared_on:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No open exclusion")
    hours, now = get_setting(db, "health.clear_hours"), timeutil.utc_now()
    ready = datetime.combine(body.symptom_free_since, datetime.min.time()) + timedelta(hours=hours)
    if body.symptom_free_since < x.started_on or now < ready:
        when = ready.strftime("%d %b %Y %H:%M")
        raise HTTPException(status.HTTP_409_CONFLICT, f"They must be free of symptoms for {hours} hours first: the earliest is {when}" if now < ready else "Symptom-free since cannot be before the exclusion started")
    x.symptom_free_since, x.cleared_on, x.cleared_by, x.clear_note = body.symptom_free_since, now.date(), user.id, body.note.strip()
    audit(db, user, "compliance.return", "staff_exclusion", x.id, None, {"symptom_free_since": str(body.symptom_free_since)})
    db.commit()
    return _exclusion(x, svc.subjects(db)[1], user_names(db), hours, now)
