"""The cooling log (60 °C or above, then 4 °C or below within 2.5 hours) and the hot-holding check."""
from datetime import timedelta

from sqlalchemy import select

from app.models import Notification
from app.services import alerts

from .helpers import MGR, STEWARD, make_lot
from .test_two_step_logs import make


def stage(point, name):
    return next(s for s in point["schedules"] if s["stage"] == name)


def go_in(client, h, point, value=70):
    done = client.post("/api/monitoring/readings/batch", headers=h, json={"equipment_id": point["id"], "readings": [
        {"schedule_id": stage(point, "Time in")["id"], "value": value, "lot_ids": [make_lot(point["location_id"])]}]})
    assert done.status_code == 201, done.text
    return done.json()[0]["id"]


def check(client, h, point, name, value, start_id):
    return client.post("/api/monitoring/readings/batch", headers=h, json={"equipment_id": point["id"], "start_reading_id": start_id,
                                                                          "readings": [{"schedule_id": stage(point, name)["id"], "value": value}]})


def titles(db, kind="time_out_missing"):
    return db.scalars(select(Notification).where(Notification.kind == kind)).all()


def test_the_cooling_template_is_a_critical_control_point_with_one_time_in_and_one_time_out(client, login, db, clock):
    point = make(client, login(MGR), db, "cooling")
    assert point["control_level"] == "ccp"
    start, out = (stage(point, n) for n in ("Time in", "Cooled to 4 °C or below"))
    assert (float(start["min_value"]), start["phase"]) == (60.0, "start")
    assert (float(out["min_value"]), float(out["max_value"]), out["max_open_minutes"], out["phase"]) == (-5.0, 4.0, 150, "finish")
    assert [s["stage"] for s in point["schedules"]] == ["Time in", "Cooled to 4 °C or below"]
    assert start["trace_lots"] is True  # the item or batch is named by choosing its lot or typing what it is
    assert make(client, login(MGR), db, "hot_holding")["control_level"] == "ccp"


def test_the_item_name_is_required_for_a_time_in(client, login, db, clock):
    point = make(client, login(MGR), db, "cooling")
    bare = client.post("/api/monitoring/readings", headers=login(STEWARD), json={"equipment_id": point["id"], "schedule_id": stage(point, "Time in")["id"], "value": 70})
    assert bare.status_code == 400


def test_the_time_out_at_4_degrees_closes_the_entry(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "cooling")
    start = go_in(client, m, point)
    assert [p["stage"] for p in client.get("/api/monitoring/pending", headers=m).json()] == ["Cooled to 4 °C or below"]
    clock.advance(minutes=140)
    assert check(client, m, point, "Cooled to 4 °C or below", 4, start).json()[0]["passed"] is True
    assert client.get("/api/monitoring/pending", headers=m).json() == []
    assert alerts.pending_time_outs(db, clock.now + timedelta(days=2)) == 0


def test_a_time_out_above_4_degrees_fails(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "cooling")
    start = go_in(client, m, point)
    clock.advance(minutes=100)
    assert check(client, m, point, "Cooled to 4 °C or below", 6, start).json()[0]["passed"] is False


def test_a_stage_over_its_limit_fails_with_a_corrective_action(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "cooling")
    start = go_in(client, m, point)
    clock.advance(minutes=100)
    late = check(client, m, point, "Cooled to 4 °C or below", 30, start).json()[0]
    assert late["passed"] is False and late["corrective_action"]["status"] == "action_required"
    assert titles(db, "monitoring_failed")


def test_cooling_has_no_running_clock_so_late_entries_raise_no_missed_time_alerts(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "cooling")
    start = go_in(client, m, point)
    assert alerts.pending_time_outs(db, clock.now + timedelta(hours=1)) == 0
    assert alerts.pending_time_outs(db, clock.now + timedelta(hours=30)) == 0  # entries are often made after the work, so nothing is ever "missed"
    assert not titles(db)
    entry = client.get("/api/monitoring/pending", headers=m).json()[0]
    assert entry["limit_minutes"] is None and entry["minutes_left"] is None
    clock.advance(hours=5)
    assert check(client, m, point, "Cooled to 4 °C or below", 3, start).status_code == 201  # a late entry is accepted, and the stage order still holds


def test_hot_holding_is_63_degrees_every_two_hours_and_a_missed_check_is_critical(client, login, db, clock):
    clock.set(2026, 3, 2, 8, 0)  # 12:00 in Dubai, after the 11:00 check has opened
    point = make(client, login(MGR), db, "hot_holding")
    holding = point["schedules"][0]
    assert (float(holding["min_value"]), holding["timing"], holding["interval_minutes"]) == (63.0, "interval", 120)
    from .test_alerts import run
    run(db, clock)
    clock.advance(minutes=40)  # past the grace: the 2 hour check is overdue
    run(db, clock)
    over = [n for n in titles(db, "monitoring_overdue") if point["name"] in n.title]
    assert over and {n.priority for n in over} == {"critical"} and "CCP check overdue" in over[0].title
    low = client.post("/api/monitoring/readings", headers=login(STEWARD), json={"equipment_id": point["id"], "schedule_id": holding["id"], "value": 62})
    assert low.status_code == 201 and low.json()["passed"] is False  # under 63 fails like any reading


def go_in_typed(client, h, point, name, value=70):
    return client.post("/api/monitoring/readings/batch", headers=h, json={"equipment_id": point["id"], "readings": [
        {"schedule_id": stage(point, "Time in")["id"], "value": value, "reference": name}]})


def test_a_dish_typed_at_time_in_gets_the_day_and_a_number_and_the_same_dish_again_the_next_number(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "cooling")
    first = go_in_typed(client, m, point, "Chicken curry")
    assert first.status_code == 201 and first.json()[0]["reference"] == "Chicken curry · 2 Mar 2026 · #1"
    start = first.json()[0]["id"]
    assert check(client, m, point, "Cooled to 4 °C or below", 3, start).json()[0]["reference"] == "Chicken curry · 2 Mar 2026 · #1"  # the later stages carry it
    other = make(client, m, db, "cooling", "BQ")
    assert go_in_typed(client, m, other, "chicken CURRY").json()[0]["reference"].endswith("#1")  # another outlet counts for itself
    second = go_in_typed(client, m, point, "Chicken curry", 71)
    assert second.json()[0]["reference"] == "Chicken curry · 2 Mar 2026 · #2"
    clock.advance(days=1)
    assert go_in_typed(client, m, point, "Chicken curry", 72).json()[0]["reference"] == "Chicken curry · 3 Mar 2026 · #1"
    assert go_in_typed(client, m, point, "Chicken curry · 3 Mar 2026 · #1", 72).json()[0]["reference"] == "Chicken curry · 3 Mar 2026 · #1"  # already labelled: kept


def test_a_received_lot_keeps_its_own_code_at_cooling(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "cooling")
    start = go_in(client, m, point)
    assert client.get("/api/monitoring/batches", headers=m).json() == []  # a lot has its own code, so it is not an in-house batch
    assert "·" not in client.get("/api/monitoring/pending", headers=m).json()[0]["item"]


def test_batches_in_storage_are_listed_for_reheating_and_marked_when_reheated(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "cooling")
    start = go_in_typed(client, m, point, "Tomato sauce").json()[0]["id"]
    listed = client.get("/api/monitoring/batches", headers=m).json()
    assert [(b["label"], b["cooled"], b["reheated"]) for b in listed] == [("Tomato sauce · 2 Mar 2026 · #1", False, False)]
    clock.advance(minutes=100)
    check(client, m, point, "Cooled to 4 °C or below", 3, start)
    assert client.get("/api/monitoring/batches", headers=m).json()[0]["cooled"] is True
    reheat = make(client, m, db, "reheating")
    out = stage(reheat, "Out of refrigeration")
    client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": reheat["id"], "readings": [{"schedule_id": out["id"], "value": 4, "reference": "Tomato sauce · 2 Mar 2026 · #1"}]})
    assert client.get("/api/monitoring/batches", headers=m).json()[0]["reheated"] is True
    clock.advance(days=6)
    assert client.get("/api/monitoring/batches", headers=m).json() == []  # past the five days
    assert len(client.get("/api/monitoring/batches?days=30", headers=m).json()) == 1


def test_the_migration_moves_an_existing_cooling_point_to_one_time_out_and_keeps_its_old_stage_for_past_readings(client, login, db, clock):
    import importlib.util, pathlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from app.models import EquipmentSchedule
    m = login(MGR)
    point = make(client, m, db, "cooling")
    new = db.get(EquipmentSchedule, stage(point, "Cooled to 4 °C or below")["id"])
    new.stage, new.max_value, new.max_open_minutes = "Within 2 hours", 10, 120               # a point made before the change: two stages at the old limits
    db.add(EquipmentSchedule(equipment_id=point["id"], stage="In storage within 4 hours", parameter="Temperature", unit="°C", value_type="number", phase="finish", source="independent_probe",
                             timing="checkpoint", min_value=-5, max_value=4, max_open_minutes=240, active=True))
    db.commit()
    custom = make(client, m, db, "cooling", "BQ")                                             # a point whose limit was changed by hand keeps it
    edited = db.get(EquipmentSchedule, stage(custom, "Cooled to 4 °C or below")["id"])
    edited.stage, edited.max_value, edited.max_open_minutes = "Within 2 hours", 8, 90
    db.commit()
    path = pathlib.Path(__file__).parent.parent / "alembic" / "versions" / "k0a4c8e2f6b3_cooling_one_time_out.py"
    spec = importlib.util.spec_from_file_location("cooling_one_out", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for _ in range(2):                                                                         # running it twice changes nothing more
        with Operations.context(MigrationContext.configure(db.connection())):
            module.upgrade()
        db.commit()
        db.expire_all()
    rows = {s.stage: s for s in db.scalars(select(EquipmentSchedule).where(EquipmentSchedule.equipment_id == point["id"]))}
    assert rows["Cooled to 4 °C or below"].max_open_minutes == 150 and float(rows["Cooled to 4 °C or below"].max_value) == 4
    assert rows["In storage within 4 hours"].active is False                                   # switched off, not deleted
    still = db.get(EquipmentSchedule, edited.id)
    assert still.stage == "Within 2 hours" and float(still.max_value) == 8
