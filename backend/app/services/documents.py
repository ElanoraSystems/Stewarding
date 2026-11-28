"""Certificates that expire (a supplier's licence or HACCP certificate, a food handler's card or health declaration), illness exclusions and the allergen matrix:
their statuses, the alerts before something runs out, and the records for reports and the inspector pack."""
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import timeutil
from ..models import ComplianceDoc, Dish, Employee, EmployeeLocation, StaffExclusion, Supplier
from ..permissions import MANAGER, SUPERVISOR
from .notify import notify, recipients
from .reference import user_names
from .settings import get_setting

SUPPLIER_KINDS = {"food_licence": "Food business licence", "haccp_cert": "HACCP or food safety certificate", "insurance": "Insurance", "audit_report": "Audit report", "other": "Other"}
STAFF_KINDS = {"food_handler_card": "Food handler card", "health_declaration": "Fitness-to-work declaration", "medical_certificate": "Medical certificate",
               "training_certificate": "Training certificate", "other": "Other"}
SYMPTOMS = {"vomiting": "Vomiting", "diarrhoea": "Diarrhoea", "fever": "Fever or sore throat", "jaundice": "Jaundice", "skin_infection": "Infected skin, cut or sore", "other": "Other illness"}
# the 14 allergens a menu must declare; the order is the order of the matrix columns
ALLERGENS = [("celery", "Celery"), ("gluten", "Cereals containing gluten"), ("crustaceans", "Crustaceans"), ("eggs", "Eggs"), ("fish", "Fish"), ("lupin", "Lupin"), ("milk", "Milk"),
             ("molluscs", "Molluscs"), ("mustard", "Mustard"), ("tree_nuts", "Tree nuts"), ("peanuts", "Peanuts"), ("sesame", "Sesame"), ("soya", "Soya"), ("sulphites", "Sulphites")]
LEVELS = {"contains": "Contains", "may_contain": "May contain"}
RANK = {"expired": 0, "due_soon": 1, "ok": 2, "no_expiry": 3}
STATUS_LABEL = {"expired": "Expired", "due_soon": "Expires soon", "ok": "In date", "no_expiry": "No expiry"}


def kinds_of(subject_type: str) -> dict[str, str]:
    return SUPPLIER_KINDS if subject_type == "supplier" else STAFF_KINDS


def status_of(expires_on: date | None, today: date, warn_days: int) -> str:
    if expires_on is None:
        return "no_expiry"
    return "expired" if expires_on < today else "due_soon" if expires_on <= today + timedelta(days=warn_days) else "ok"


def subjects(db: Session) -> tuple[dict[int, str], dict[int, str]]:
    return ({s.id: s.name for s in db.scalars(select(Supplier))}, {e.id: e.full_name for e in db.scalars(select(Employee))})


def serialize(doc: ComplianceDoc, names: tuple[dict[int, str], dict[int, str]], today: date, warn_days: int) -> dict:
    status = status_of(doc.expires_on, today, warn_days)
    pool = names[0] if doc.subject_type == "supplier" else names[1]
    return {"id": doc.id, "subject_type": doc.subject_type, "subject_id": doc.subject_id, "subject": pool.get(doc.subject_id, ""), "kind": doc.kind,
            "kind_label": kinds_of(doc.subject_type).get(doc.kind, doc.kind), "reference": doc.reference, "issued_on": doc.issued_on.isoformat() if doc.issued_on else None,
            "expires_on": doc.expires_on.isoformat() if doc.expires_on else None, "days_left": (doc.expires_on - today).days if doc.expires_on else None,
            "status": status, "status_label": STATUS_LABEL[status], "notes": doc.notes, "active": doc.active}


def supplier_summary(db: Session, today: date) -> dict[int, dict]:
    """Each supplier's worst document status and the date it runs out; a supplier with no documents is not listed."""
    warn, found = get_setting(db, "docs.warn_days"), {}
    for doc in db.scalars(select(ComplianceDoc).where(ComplianceDoc.subject_type == "supplier", ComplianceDoc.active.is_(True))):
        status = status_of(doc.expires_on, today, warn)
        current = found.get(doc.subject_id)
        if current is None or (RANK[status], doc.expires_on or date.max) < (RANK[current["status"]], current["expires_on"] or date.max):
            found[doc.subject_id] = {"status": status, "status_label": STATUS_LABEL[status], "expires_on": doc.expires_on.isoformat() if doc.expires_on else None}
    return found


def _staff_place(db: Session, employee_id: int) -> int | None:
    return db.scalar(select(EmployeeLocation.location_id).where(EmployeeLocation.employee_id == employee_id).order_by(EmployeeLocation.location_id))


def alerts(db: Session, now: datetime) -> int:
    """One alert when a document comes within its warning period and one when it expires; a renewal replaces the document, so the old one stops."""
    warn, today, created = get_setting(db, "docs.warn_days"), now.date(), 0
    sup, emp = subjects(db)
    for doc in db.scalars(select(ComplianceDoc).where(ComplianceDoc.active.is_(True), ComplianceDoc.expires_on.is_not(None))):
        status = status_of(doc.expires_on, today, warn)
        if status not in ("expired", "due_soon"):
            continue
        place = _staff_place(db, doc.subject_id) if doc.subject_type == "staff" else None
        who = recipients(db, place, SUPERVISOR, MANAGER) if doc.subject_type == "staff" else recipients(db, None, MANAGER)
        name = (sup if doc.subject_type == "supplier" else emp).get(doc.subject_id, "")
        what = f"{name}: {kinds_of(doc.subject_type).get(doc.kind, doc.kind)}"
        created += notify(db, who, "doc_expired" if status == "expired" else "doc_due", f"{what} {'has expired' if status == 'expired' else 'expires on ' + doc.expires_on.strftime('%d %b %Y')}",
                          key=f"doc_{status}:{doc.id}:{doc.expires_on}", priority="high" if status == "expired" else "normal", location_id=place, link="/compliance")
    return created


def open_exclusions(db: Session) -> list[StaffExclusion]:
    return list(db.scalars(select(StaffExclusion).where(StaffExclusion.cleared_on.is_(None)).order_by(StaffExclusion.started_on)))


def groups(db: Session, day_from: date, day_to: date) -> list[dict]:
    """The certificates and health register: supplier documents, staff documents, and illness exclusions that started in the period."""
    names, today, warn, who = subjects(db), timeutil.utc_now().date(), get_setting(db, "docs.warn_days"), user_names(db)
    out = []
    for subject_type, title in (("supplier", "Supplier documents"), ("staff", "Staff certificates and declarations")):
        rows = []
        for doc in sorted(db.scalars(select(ComplianceDoc).where(ComplianceDoc.subject_type == subject_type, ComplianceDoc.active.is_(True))), key=lambda d: (d.expires_on or date.max, d.id)):
            s = serialize(doc, names, today, warn)
            rows.append({"who": s["subject"], "kind": s["kind_label"], "reference": s["reference"], "issued": doc.issued_on.strftime("%d %b %Y") if doc.issued_on else "",
                         "expires": doc.expires_on.strftime("%d %b %Y") if doc.expires_on else "No expiry", "status": s["status_label"], "notes": doc.notes,
                         "_tone": {"status": {"expired": "bad", "due_soon": "warn"}.get(s["status"], "ok")}})
        bad = sum(1 for r in rows if r["status"] == "Expired")
        out.append({"title": title, "meta": [("Warning period", f"{warn} days")], "columns": [("who", "Supplier" if subject_type == "supplier" else "Employee"), ("kind", "Document"), ("reference", "Reference"),
                    ("issued", "Issued"), ("expires", "Expires"), ("status", "Status"), ("notes", "Notes")], "rows": rows,
                    "totals": [("Documents", len(rows)), ("Expired", bad), ("Expire soon", sum(1 for r in rows if r["status"] == "Expires soon"))], "empty": "No documents recorded."})
    rows = []
    for x in db.scalars(select(StaffExclusion).where(StaffExclusion.started_on >= day_from, StaffExclusion.started_on <= day_to).order_by(StaffExclusion.started_on)):
        rows.append({"who": names[1].get(x.employee_id, ""), "symptoms": SYMPTOMS.get(x.symptoms, x.symptoms), "started": x.started_on.strftime("%d %b %Y"), "note": x.note,
                     "free_since": x.symptom_free_since.strftime("%d %b %Y") if x.symptom_free_since else "", "returned": x.cleared_on.strftime("%d %b %Y") if x.cleared_on else "Still excluded",
                     "cleared_by": who.get(x.cleared_by, "") if x.cleared_by else "", "_tone": {} if x.cleared_on else {"returned": "bad"}})
    out.append({"title": "Illness exclusions from food handling", "meta": [], "columns": [("who", "Employee"), ("symptoms", "Symptoms"), ("started", "Excluded from"), ("note", "Note"),
                ("free_since", "Symptom-free since"), ("returned", "Returned to food work"), ("cleared_by", "Cleared by")], "rows": rows,
                "totals": [("Exclusions", len(rows)), ("Still excluded", sum(1 for r in rows if r["returned"] == "Still excluded"))], "empty": "No illness exclusions in this period."})
    return out


def dish_groups(db: Session) -> list[dict]:
    """The allergen matrix: a row per dish, a column per allergen, with who last reviewed it."""
    today, review_days, who = timeutil.utc_now().date(), get_setting(db, "allergen.review_days"), user_names(db)
    rows = []
    for d in db.scalars(select(Dish).where(Dish.active.is_(True)).order_by(Dish.category, Dish.name)):
        due = d.reviewed_on is None or (today - d.reviewed_on).days > review_days
        rows.append({"dish": d.name, "category": d.category, **{k: LEVELS.get(d.allergens.get(k, ""), "") for k, _ in ALLERGENS},
                     "reviewed": (f"{d.reviewed_on:%d %b %Y} by {who.get(d.reviewed_by, '')}" if d.reviewed_on else "Never reviewed") + (" (review due)" if due else ""),
                     "_tone": {k: "bad" for k, _ in ALLERGENS if d.allergens.get(k) == "contains"} | {k: "warn" for k, _ in ALLERGENS if d.allergens.get(k) == "may_contain"} | ({"reviewed": "warn"} if due else {})})
    return [{"title": "Allergen matrix", "meta": [("Allergens", "the 14 that must be declared"), ("Review", f"every {review_days} days")], "columns": [("dish", "Dish"), ("category", "Category")]
             + [(k, label) for k, label in ALLERGENS] + [("reviewed", "Last reviewed")], "rows": rows, "totals": [("Dishes", len(rows))], "empty": "No dishes entered."}]
