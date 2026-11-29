from datetime import date, timedelta

from sqlalchemy import select

from app.models import Employee, Supplier

from .helpers import MGR, STEWARD, SUP, SUP_RB
from .test_alerts import notes, run


def supplier_id(db):
    db.add(Supplier(name="Gulf Fresh Foods", name_key="gulf fresh foods"))
    db.commit()
    return db.scalar(select(Supplier.id).where(Supplier.name_key == "gulf fresh foods"))


def doc(subject_type, subject_id, expires, kind="food_licence", **over):
    return {"subject_type": subject_type, "subject_id": subject_id, "kind": kind, "reference": "FL-1", "expires_on": expires.isoformat() if expires else None, **over}


def test_documents_are_in_date_expiring_or_expired_and_a_renewal_replaces_the_old_one(client, login, db, clock):
    clock.set(2026, 3, 2, 8, 0)
    m, today, sid = login(MGR), date(2026, 3, 2), supplier_id(db)
    for expires in (today - timedelta(days=1), today + timedelta(days=10), today + timedelta(days=200)):
        assert client.post("/api/compliance/docs", json=doc("supplier", sid, expires, kind=("food_licence", "haccp_cert", "insurance")[(expires - today).days > 100 and 2 or (expires - today).days > 0 and 1 or 0]), headers=m).status_code == 201
    listed = client.get("/api/compliance/docs", headers=m).json()
    assert [i["status"] for i in listed["items"]] == ["expired", "due_soon", "ok"] and listed["counts"] == {"expired": 1, "due_soon": 1, "ok": 1, "no_expiry": 0}
    assert next(x for x in client.get("/api/suppliers", headers=m).json() if x["id"] == sid)["documents"]["status"] == "expired"  # the worst one shows on the supplier
    renewed = client.post("/api/compliance/docs", json=doc("supplier", sid, today + timedelta(days=365), reference="FL-2"), headers=m)
    assert renewed.status_code == 201
    after = client.get("/api/compliance/docs", headers=m).json()
    assert sorted(i["status"] for i in after["items"]) == ["due_soon", "ok", "ok"] and len(client.get("/api/compliance/docs?include_old=true", headers=m).json()["items"]) == 4


def test_a_document_must_make_sense_and_only_reviewers_can_see_them(client, login, db, clock):
    m, sid = login(MGR), supplier_id(db)
    assert client.post("/api/compliance/docs", json=doc("supplier", sid, date(2026, 1, 1), kind="food_handler_card"), headers=m).status_code == 422  # a staff kind for a supplier
    assert client.post("/api/compliance/docs", json=doc("supplier", sid, date(2026, 1, 1), issued_on="2026-06-01"), headers=m).status_code == 422
    assert client.post("/api/compliance/docs", json=doc("supplier", 9999, None), headers=m).status_code == 404
    assert client.get("/api/compliance/docs", headers=login(STEWARD)).status_code == 403
    assert client.post("/api/compliance/docs", json=doc("supplier", sid, None), headers=login(STEWARD)).status_code == 403


def test_a_supervisor_only_sees_and_records_documents_of_staff_at_their_outlets(client, login, db, clock):
    mk = db.scalar(select(Employee.id).where(Employee.employee_code == "E004"))
    rb = db.scalar(select(Employee.id).where(Employee.employee_code == "E006"))
    sup = login(SUP_RB)
    assert client.post("/api/compliance/docs", json=doc("staff", rb, date(2027, 1, 1), kind="food_handler_card"), headers=sup).status_code == 201
    assert client.post("/api/compliance/docs", json=doc("staff", mk, date(2027, 1, 1), kind="food_handler_card"), headers=sup).status_code in (403, 404)
    assert [i["subject_id"] for i in client.get("/api/compliance/docs?subject_type=staff", headers=sup).json()["items"]] == [rb]
    people = {p["id"] for p in client.get("/api/compliance/people", headers=sup).json()["staff"]}
    assert rb in people and mk not in people


def test_an_alert_goes_out_once_when_a_document_is_about_to_expire_and_once_when_it_has(client, login, db, clock):
    clock.set(2026, 3, 2, 8, 0)
    m, sid = login(MGR), supplier_id(db)
    client.post("/api/compliance/docs", json=doc("supplier", sid, date(2026, 3, 12)), headers=m)
    run(db, clock)
    run(db, clock)
    assert len(notes(db, "doc_due")) >= 1 and len({n.dedupe_key for n in notes(db, "doc_due")}) == 1 and notes(db, "doc_expired") == []
    clock.advance(days=11)
    run(db, clock)
    assert len({n.dedupe_key for n in notes(db, "doc_expired")}) == 1


def test_a_person_is_excluded_for_illness_and_returns_only_after_enough_symptom_free_hours(client, login, db, clock):
    clock.set(2026, 3, 2, 8, 0)
    sup = login(SUP)
    emp = db.scalar(select(Employee.id).where(Employee.employee_code == "E005"))
    made = client.post("/api/compliance/exclusions", json={"employee_id": emp, "symptoms": "vomiting", "note": "Sent home"}, headers=sup)
    assert made.status_code == 201 and made.json()["excluded"] is True
    assert {n.link for n in notes(db, "staff_excluded")} == {"/compliance?tab=health"}
    assert client.post("/api/compliance/exclusions", json={"employee_id": emp, "symptoms": "fever"}, headers=sup).status_code == 409
    xid = made.json()["id"]
    early = client.post(f"/api/compliance/exclusions/{xid}/return", json={"symptom_free_since": "2026-03-01", "note": "Feeling better"}, headers=sup)
    assert early.status_code == 409 and "48 hours" in early.json()["detail"]
    clock.advance(days=3)
    back = client.post(f"/api/compliance/exclusions/{xid}/return", json={"symptom_free_since": "2026-03-03", "note": "Symptom-free two days"}, headers=sup)
    assert back.status_code == 200 and back.json()["excluded"] is False and back.json()["cleared_by"]
    listed = client.get("/api/compliance/exclusions", headers=sup).json()["items"]
    assert len(listed) == 1 and listed[0]["employee"]
    assert client.post(f"/api/compliance/exclusions/{xid}/return", json={"symptom_free_since": "2026-03-03", "note": "Again again"}, headers=sup).status_code == 404


def test_the_allergen_matrix_lists_the_14_allergens_and_staff_can_see_but_not_edit_it(client, login, db, clock):
    m, steward = login(MGR), login(STEWARD)
    made = client.post("/api/allergens", json={"name": "Chicken satay", "category": "Starter", "ingredients": "Chicken, peanut sauce", "allergens": {"peanuts": "contains", "soya": "may_contain"}}, headers=m)
    assert made.status_code == 201 and made.json()["review_due"] is False
    matrix = client.get("/api/allergens", headers=steward).json()
    assert len(matrix["allergens"]) == 14 and matrix["dishes"][0]["allergens"] == {"peanuts": "contains", "soya": "may_contain"}
    assert client.post("/api/allergens", json={"name": "Another", "allergens": {}}, headers=steward).status_code == 403
    assert client.post("/api/allergens", json={"name": "chicken  SATAY", "allergens": {}}, headers=m).status_code == 409
    assert client.post("/api/allergens", json={"name": "Odd dish", "allergens": {"cats": "contains"}}, headers=m).status_code == 422
    assert client.post("/api/allergens", json={"name": "Odd dish", "allergens": {"eggs": "sometimes"}}, headers=m).status_code == 422
    changed = client.put(f"/api/allergens/{made.json()['id']}", json={"allergens": {"peanuts": "contains", "eggs": "contains"}}, headers=login(SUP)).json()
    assert changed["allergens"] == {"peanuts": "contains", "eggs": "contains"} and changed["reviewed_by"]


def test_a_dish_not_reviewed_for_a_year_is_due_for_review(client, login, db, clock):
    from app.models import Dish
    m = login(MGR)
    did = client.post("/api/allergens", json={"name": "Old dish", "allergens": {}}, headers=m).json()["id"]
    dish = db.get(Dish, did)
    dish.reviewed_on = clock.now.date() - timedelta(days=400)
    db.commit()
    assert client.get("/api/allergens", headers=m).json()["dishes"][0]["review_due"] is True
    assert client.post(f"/api/allergens/{did}/review", headers=m).json()["review_due"] is False


def test_the_registers_are_reports_and_chapters_of_the_inspector_pack(client, login, db, clock):
    from datetime import datetime
    from app.services.inspector_pack import build_pack
    m, sid = login(MGR), supplier_id(db)
    client.post("/api/compliance/docs", json=doc("supplier", sid, date(2020, 1, 1)), headers=m)
    client.post("/api/allergens", json={"name": "Fish pie", "allergens": {"fish": "contains", "milk": "contains"}}, headers=m)
    cert = client.get("/api/reports/records/certificates?date_from=2026-01-01&date_to=2026-12-31", headers=m).json()
    assert cert["groups"][0]["rows"][0]["status"] == "Expired"
    matrix = client.get("/api/reports/records/allergens?date_from=2026-01-01&date_to=2026-12-31", headers=m).json()["groups"][0]["rows"][0]
    assert matrix["fish"] == "Contains" and matrix["peanuts"] == ""
    doc_ = build_pack(db, datetime(2026, 3, 2, 12), None, date(2026, 3, 2), date(2026, 3, 2), None, "Tester", True)
    chapters = [g["chapter"] for g in doc_["groups"] if g.get("chapter")]
    assert any("Allergen matrix" in c for c in chapters) and any("Certificates and health register" in c for c in chapters)
