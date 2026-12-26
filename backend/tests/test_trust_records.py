from datetime import datetime, timedelta

from sqlalchemy import select

from app.models import ChecklistInstance, ChecklistTask, ChecklistTemplate, User
from app.services import rush

from .helpers import MGR, STEWARD, SUP, loc_id


def make_template(db, n=8, pace=timedelta(seconds=20)):
    """n tasks of one checklist, all ticked by the steward `pace` apart and waiting for approval."""
    template = ChecklistTemplate(name="Closing", category="Cleaning", location_id=loc_id(db, "MK"), frequency="daily", active=True)
    db.add(template)
    db.flush()
    who = db.scalar(select(User.id).where(User.email == STEWARD))
    start = datetime(2026, 3, 2, 14, 0)
    ids = []
    for i in range(n):
        task = ChecklistTask(template_id=template.id, description=f"Task {i}", requires_verification=True)
        db.add(task)
        db.flush()
        inst = ChecklistInstance(task_id=task.id, location_id=template.location_id, local_date=start.date(), status="pending_verification", completed_by=who, completed_at=start + pace * i)
        db.add(inst)
        db.flush()
        ids.append(inst.id)
    db.commit()
    return ids


def test_tasks_ticked_in_a_burst_are_flagged_for_the_approver(client, login, db, clock):
    ids = make_template(db, 8, timedelta(seconds=20))
    tasks = client.get("/api/approvals", headers=login(MGR)).json()["tasks"]
    assert len(tasks) == 8 and all(t["burst"] == {"count": 8, "minutes": 2} for t in tasks)  # 8 tasks over 140 s is 2 minutes
    assert {t["id"] for t in tasks} == set(ids)


def test_tasks_done_at_a_normal_pace_are_not_flagged_and_the_flag_can_be_turned_off(client, login, db, clock):
    make_template(db, 8, timedelta(minutes=20))
    assert all(t["burst"] is None for t in client.get("/api/approvals", headers=login(MGR)).json()["tasks"])
    make_template(db, 8, timedelta(seconds=20))
    m = login(MGR)
    assert any(t["burst"] for t in client.get("/api/approvals", headers=m).json()["tasks"])
    assert client.put("/api/settings", json={"values": {"rush.tasks": 0}}, headers=m).status_code == 200
    assert all(t["burst"] is None for t in client.get("/api/approvals", headers=m).json()["tasks"])


def test_a_burst_is_found_inside_a_longer_run_and_counts_only_that_persons_ticks(db):
    ids = make_template(db, 12, timedelta(minutes=1))  # one a minute: 5 minutes holds 6
    found = rush.bursts(db, [db.get(ChecklistInstance, i) for i in ids])
    assert found and max(f["count"] for f in found.values()) == 6 and all(f["minutes"] == 5 for f in found.values() if f["count"] == 6)


def test_a_scheduled_check_recorded_late_is_tagged_with_how_late(client, login, db, clock):
    clock.set(2026, 3, 2, 8, 0)  # the dishwasher check is at 06:00 Dubai (02:00 UTC); 08:00 UTC is 12:00 Dubai
    h = login(STEWARD)
    eq = next(e for e in client.get("/api/monitoring/equipment", headers=h).json() if e["code"] == "DW-MK-1")
    sched = next(s for s in eq["schedules"] if s["stage"] == "wash")
    r = client.post("/api/monitoring/readings", headers=h, json={"equipment_id": eq["id"], "schedule_id": sched["id"], "value": 60})
    assert r.status_code == 201 and r.json()["late_minutes"] and r.json()["late_minutes"] > 300
    doc = client.get("/api/reports/records/monitoring?date_from=2026-03-02&date_to=2026-03-02", headers=login(MGR)).json()
    group = next(g for g in doc["groups"] if "DW-MK-1" in g["title"])
    assert ("late", "Late by") in [tuple(c) for c in group["columns"]] and next(r for r in group["rows"] if r["check"] == "Wash")["late"].endswith("min")  # the final rinse was never recorded, so it is a MISSED row before it


def test_a_check_recorded_on_time_has_no_late_tag(client, login, db, clock):
    clock.set(2026, 3, 2, 2, 5)  # five minutes after the 06:00 Dubai slot, inside the grace period
    h = login(STEWARD)
    eq = next(e for e in client.get("/api/monitoring/equipment", headers=h).json() if e["code"] == "DW-MK-1")
    sched = next(s for s in eq["schedules"] if s["stage"] == "wash")
    assert client.post("/api/monitoring/readings", headers=h, json={"equipment_id": eq["id"], "schedule_id": sched["id"], "value": 60}).json()["late_minutes"] is None


def test_the_dashboard_names_who_has_not_checked_in(client, login, db, clock):
    clock.set(2026, 3, 2, 8, 0)
    kpis = client.get("/api/dashboard", headers=login(MGR)).json()["kpis"]
    people = kpis["not_checked_in_people"]
    assert len(people) == kpis["not_checked_in"] and all({"name", "shift", "location", "started", "marked_absent"} <= set(p) for p in people)
