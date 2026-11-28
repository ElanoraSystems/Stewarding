from datetime import datetime

from sqlalchemy import select

from app.models import ChecklistInstance, ChecklistTask, ChecklistTemplate
from app.services import inspector_pack

from .helpers import MGR, STEWARD, SUP, loc_id


def sighting(client, h, db, **over):
    body = {"location_id": loc_id(db, "MK"), "kind": "sighting", "pest": "rodent", "area": "Dry store", "details": "Droppings behind the flour bins", "action": "Cleaned and sealed the bins", **over}
    return client.post("/api/pest", json=body, headers=h)


def test_a_sighting_opens_a_capa_and_a_contractor_visit_does_not(client, login, db, clock):
    steward = login(STEWARD)
    made = sighting(client, steward, db)
    assert made.status_code == 201 and made.json()["capa"].startswith("CAPA-")
    capas = client.get("/api/capa", headers=login(MGR)).json()["items"]
    assert len(capas) == 1 and capas[0]["source"] == "pest" and capas[0]["severity"] == "high" and capas[0]["correction"] == "Cleaned and sealed the bins"
    visit = {"location_id": loc_id(db, "MK"), "kind": "visit", "pest": "none", "area": "Whole kitchen", "contractor": "SafeGuard Pest Control", "details": "Routine visit", "action": "Bait stations checked"}
    assert client.post("/api/pest", json=visit, headers=login(SUP)).json()["capa"] is None
    assert len(client.get("/api/capa", headers=login(MGR)).json()["items"]) == 1
    assert [x["kind"] for x in client.get("/api/pest", headers=steward).json()] == ["visit", "sighting"]


def test_a_sighting_must_say_what_was_seen_and_a_visit_who_came(client, login, db, clock):
    h = login(STEWARD)
    assert sighting(client, h, db, pest="none").status_code == 422
    assert sighting(client, h, db, details="x").status_code == 422
    assert client.post("/api/pest", json={"location_id": loc_id(db, "MK"), "kind": "visit", "pest": "none", "area": "Kitchen"}, headers=h).status_code == 422
    assert sighting(client, h, db, logged_on="2099-01-01").status_code == 400


def make_cleaning(db, category="Cleaning"):
    template = ChecklistTemplate(name="Kitchen deep clean", category=category, location_id=loc_id(db, "MK"), frequency="daily", active=True)
    db.add(template)
    db.flush()
    task = ChecklistTask(template_id=template.id, description="Descale the combi oven", instructions="Run the descale programme, rinse twice")
    db.add(task)
    db.flush()
    for day, status in ((2, "verified"), (3, "not_started")):
        db.add(ChecklistInstance(task_id=task.id, location_id=template.location_id, local_date=datetime(2026, 3, day).date(), status=status))
    db.commit()


def test_the_cleaning_record_lists_the_cleaning_checklists_with_how_they_went(client, login, db, clock):
    clock.set(2026, 3, 5, 8, 0)
    make_cleaning(db)
    template = ChecklistTemplate(name="Fire exits", category="Safety", location_id=loc_id(db, "MK"), frequency="daily", active=True)  # another category is not cleaning
    db.add(template)
    db.flush()
    db.add(ChecklistTask(template_id=template.id, description="Check the fire exit is clear"))
    db.commit()
    doc = client.get("/api/reports/records/cleaning?date_from=2026-03-01&date_to=2026-03-31", headers=login(MGR)).json()
    all_rows = [r for g in doc["groups"] for r in g["rows"]]
    assert not any(r["area"] == "Fire exits" for r in all_rows)
    rows = [r for r in all_rows if r["area"] == "Kitchen deep clean"]
    assert len(rows) == 1 and rows[0]["task"] == "Descale the combi oven" and rows[0]["method"].startswith("Run the descale")
    assert (rows[0]["expected"], rows[0]["done"], rows[0]["missed"]) == (2, 1, 1)


def test_the_inspector_pack_carries_the_capa_cleaning_and_pest_chapters_and_summary_lines(client, login, db, clock):
    clock.set(2026, 3, 5, 8, 0)
    make_cleaning(db)
    sighting(client, login(STEWARD), db)
    doc = inspector_pack.build_pack(db, clock.now, None, datetime(2026, 3, 1).date(), datetime(2026, 3, 31).date(), None, "Tester", True)
    chapters = [g["chapter"] for g in doc["groups"] if g.get("chapter")]
    assert any("CAPA register" in c for c in chapters) and any("Cleaning schedule" in c for c in chapters) and any("Pest control log" in c for c in chapters)
    summary = {r["measure"]: r["count"] for r in doc["groups"][0]["rows"]}
    assert summary["CAPAs raised"] == 1 and summary["CAPAs not yet closed"] == 1 and summary["Pest sightings"] == 1


def test_the_dashboard_counts_the_capas_still_to_be_put_right(client, login, db, clock):
    clock.set(2026, 3, 5, 8, 0)
    sighting(client, login(STEWARD), db)
    client.post("/api/capa", json={"source": "audit", "title": "Late one", "location_id": loc_id(db, "MK"), "due_date": "2026-03-01"}, headers=login(MGR))
    assert client.get("/api/dashboard", headers=login(MGR)).json()["kpis"]["capa"] == {"open": 2, "overdue": 1, "awaiting_check": 0}
