import base64

from .helpers import MGR, STEWARD, loc_id, make_lot

ONE_PIXEL = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def make(client, h, db, template, loc="MK"):
    return client.post("/api/equipment/from-template", json={"template": template, "location_id": loc_id(db, loc)}, headers=h).json()


def checks(point, phase):
    return [c for c in point["schedules"] if c["phase"] == phase]


def start(client, h, point):
    lot = make_lot(point["location_id"])
    return client.post("/api/monitoring/readings/batch", headers=h, json={"equipment_id": point["id"], "readings": [
        {"schedule_id": c["id"], "value": 3, "lot_ids": [lot]} for c in checks(point, "start")]})


def finish(client, h, point, start_id, **over):
    """Records the time out; a cooling log's stages (each with its own deadline) are recorded one after the other, and the last answer is returned."""
    stages: dict = {}
    for c in checks(point, "finish"):
        stages.setdefault(c["max_open_minutes"] or 0, []).append(c)
    for _, group in sorted(stages.items()):
        readings = [{"schedule_id": c["id"], "value": 1 if c["value_type"] == "yes_no" else 3} for c in group]
        done = client.post("/api/monitoring/readings/batch", headers=h, json={"equipment_id": point["id"], "start_reading_id": start_id, "readings": readings, **over})
        if done.status_code != 201:
            return done
    return done


def test_defrosting_and_cooling_are_two_step_and_cooking_is_not(client, login, db, clock):
    m = login(MGR)
    phases = {t: {c["phase"] for c in make(client, m, db, t)["schedules"]} for t in ("defrosting", "cooling", "cooking")}
    assert phases == {"defrosting": {"start", "finish"}, "cooling": {"start", "finish"}, "cooking": {None}}
    cooking = make(client, m, db, "cooking", "BQ")
    assert all(c["require_reference"] and c["reference_label"] == "Item or product name" and not c["trace_lots"] for c in cooking["schedules"])
    for template in ("defrosting", "cooling", "reheating"):
        point = make(client, m, db, template, "BQ")
        assert all(c["trace_lots"] and not c["require_reference"] for c in point["schedules"] if c["phase"] != "finish")
        assert not any(c["trace_lots"] for c in point["schedules"] if c["phase"] == "finish")


def test_a_time_in_stays_pending_until_the_time_out_is_recorded(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "defrosting")
    started = start(client, login(STEWARD), point).json()
    pending = client.get("/api/monitoring/pending", headers=m).json()
    assert [(p["equipment_id"], p["item"]) for p in pending] == [(point["id"], started[0]["reference"])] and started[0]["reference"].startswith("POU-TEST-")
    due = [d for d in client.get("/api/monitoring/due", headers=m).json() if d["equipment_id"] == point["id"]]
    assert {d["stage"] for d in due} == {"Time in"}

    assert finish(client, m, point, None).status_code == 400
    done = finish(client, m, point, started[0]["id"])
    assert done.status_code == 201 and {r["reference"] for r in done.json()} == {started[0]["reference"]}
    assert client.get("/api/monitoring/pending", headers=m).json() == []
    assert finish(client, m, point, started[0]["id"]).status_code == 409


def test_a_time_out_cannot_close_an_entry_of_another_point(client, login, db, clock):
    m = login(MGR)
    one, other = make(client, m, db, "defrosting"), make(client, m, db, "cooling")
    started = start(client, m, one).json()
    assert finish(client, m, other, started[0]["id"]).status_code == 400


def test_the_monitoring_record_lists_every_point_and_shows_pending_time_outs(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "defrosting")
    make(client, m, db, "chiller")
    start(client, m, point)
    doc = client.get("/api/reports/records/monitoring?date_from=2026-03-02&date_to=2026-03-02", headers=m).json()
    titles = [g["title"] for g in doc["groups"]]
    assert any("Chiller" in t for t in titles) and any("Defrosting" in t for t in titles)
    group = next(g for g in doc["groups"] if "Defrosting" in g["title"])
    assert [k for k, _ in group["columns"]][:4] == ["date", "reference", "time_in", "start"]  # one row per batch: time in and time out side by side
    assert group["rows"][0]["time_out"] == "Pending" and dict(group["totals"])["Waiting for time out"] == 1


def test_a_template_point_can_be_renamed(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "cooking")
    renamed = client.put(f"/api/equipment/{point['id']}", json={"name": "Hot kitchen cooking"}, headers=m)
    assert renamed.status_code == 200 and renamed.json()["name"] == "Hot kitchen cooking"


def test_date_and_time_fields_and_forms_without_a_schedule(client, login, db, clock):
    m = login(MGR)
    body = {"name": "Pest control visit", "kind": "Other", "location_ids": [loc_id(db, "MK")], "frequency": {"mode": "on_demand"},
            "fields": [{"title": "Visit date", "value_type": "date"}, {"title": "Arrival time", "value_type": "time"}]}
    made = client.post("/api/equipment/forms", json=body, headers=m)
    assert made.status_code == 201, made.text
    point = made.json()["points"][0]
    assert {c["timing"] for c in point["schedules"]} == {"manual"}
    assert [d for d in client.get("/api/monitoring/due", headers=m).json() if d["equipment_id"] == point["id"]] == []
    date_check, time_check = point["schedules"]
    ok = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": [
        {"schedule_id": date_check["id"], "answer": "2026-03-02"}, {"schedule_id": time_check["id"], "answer": "14:30"}]})
    assert ok.status_code == 201 and [r["display"] for r in ok.json()] == ["2026-03-02", "14:30"]
    bad = client.post("/api/monitoring/readings", headers=m, json={"equipment_id": point["id"], "schedule_id": date_check["id"], "answer": "31/02/2026"})
    assert bad.status_code == 400


def test_an_existing_check_can_be_turned_into_a_time_in_and_keeps_its_step_when_edited_by_other_clients(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "chiller")
    sched = point["schedules"][0]
    body = {"stage": sched["stage"], "parameter": "Temperature", "unit": "C", "value_type": "number", "timing": "checkpoint",
            "min_value": 0, "max_value": 5, "phase": "start", "require_reference": True, "reference_label": "Item name"}
    edited = client.put(f"/api/equipment/schedules/{sched['id']}", json=body, headers=m).json()
    assert (edited["phase"], edited["reference_label"]) == ("start", "Item name")
    body.pop("phase"), body.pop("reference_label")
    assert client.put(f"/api/equipment/schedules/{sched['id']}", json=body, headers=m).json()["phase"] == "start"


def test_a_scheduled_check_cannot_be_recorded_twice_for_the_same_time(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "chiller")
    morning = point["schedules"][0]
    body = {"equipment_id": point["id"], "schedule_id": morning["id"], "value": 3}
    clock.set(2026, 3, 2, 4, 30)
    assert client.post("/api/monitoring/readings", json=body, headers=m).status_code == 201
    again = client.post("/api/monitoring/readings", json=body, headers=m)
    assert again.status_code == 409 and "already recorded" in again.json()["detail"]
    due = [d for d in client.get("/api/monitoring/due", headers=m).json() if d["schedule_id"] == morning["id"]]
    assert [d["status"] for d in due] == ["done"]
    clock.advance(days=1)
    assert client.post("/api/monitoring/readings", json=body, headers=m).status_code == 201


def test_a_reviewer_rejects_readings_and_the_check_can_be_recorded_again(client, login, db, clock):
    m, steward, sup = login(MGR), login(STEWARD), login("sup.mk@example.test")
    point = make(client, m, db, "chiller")
    morning = point["schedules"][0]
    body = {"equipment_id": point["id"], "schedule_id": morning["id"], "value": 3}
    clock.set(2026, 3, 2, 4, 30)
    first = client.post("/api/monitoring/readings", json=body, headers=steward).json()
    assert client.post("/api/monitoring/readings", json=body, headers=steward).status_code == 409
    url = "/api/monitoring/readings/reject"
    assert client.post(url, json={"reading_ids": [first["id"]], "reason": "Probe was not in the product"}, headers=steward).status_code == 403
    assert client.post(url, json={"reading_ids": [first["id"]], "reason": "x"}, headers=sup).status_code == 422
    assert client.post(url, json={"reading_ids": [first["id"]], "reason": "Probe was not in the product"}, headers=sup).json() == {"rejected": 1, "skipped": 0}
    assert client.post(url, json={"reading_ids": [first["id"]], "reason": "Probe was not in the product"}, headers=sup).json() == {"rejected": 0, "skipped": 1}
    assert client.post(f"/api/monitoring/readings/{first['id']}/review", headers=m).status_code == 409
    shown = client.get("/api/monitoring/readings", headers=m).json()["items"][0]
    assert shown["reject_reason"] == "Probe was not in the product" and shown["rejected_by_name"] == "Sam Supervisor"
    assert client.post("/api/monitoring/readings", json=body, headers=steward).status_code == 201
    note = client.get("/api/notifications", headers=steward).json()["items"]
    assert any(n["title"] == "Record again: Morning temperature" for n in note)


def form_body(**over):
    return {"name": "Handover", "kind": "Other", "location_ids": [1], "frequency": {"mode": "on_demand"}, "fields": [
        {"title": "Handover notes", "value_type": "text", "required": True},
        {"title": "Extra comment", "value_type": "text", "required": False},
        {"title": "Supervisor signature", "value_type": "signature", "required": True},
        {"title": "Photo of the area", "value_type": "image", "required": False}], **over}


def upload_png(client, h):
    png = ONE_PIXEL
    return client.post("/api/uploads", files={"file": ("sig.png", png, "image/png")}, headers=h).json()["name"]


def test_signature_and_image_answers_and_optional_questions(client, login, db, clock):
    m = login(MGR)
    point = client.post("/api/equipment/forms", json=form_body(), headers=m).json()["points"][0]
    notes, extra, sign, photo = point["schedules"]
    assert [c["required"] for c in point["schedules"]] == [True, False, True, False]
    assert [c["value_type"] for c in point["schedules"]][2:] == ["signature", "image"]
    # optional questions never become due or overdue
    assert [d for d in client.get("/api/monitoring/due", headers=m).json() if d["equipment_id"] == point["id"]] == []
    send = lambda items: client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": items})
    name = upload_png(client, m)
    assert send([{"schedule_id": notes["id"], "answer": "All clear"}]).status_code == 400            # signature missing
    assert send([{"schedule_id": notes["id"], "answer": "All clear"}, {"schedule_id": sign["id"], "answer": "nope.png"}]).status_code == 400
    ok = send([{"schedule_id": notes["id"], "answer": "All clear"}, {"schedule_id": sign["id"], "answer": name}])
    assert ok.status_code == 201 and [r["value_type"] for r in ok.json()] == ["text", "signature"]
    assert ok.json()[1]["display"] == name
    pdf = client.get("/api/reports/records/monitoring/export?fmt=pdf&date_from=2026-03-02&date_to=2026-03-02", headers=m)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    both = send([{"schedule_id": notes["id"], "answer": "Again"}, {"schedule_id": sign["id"], "answer": name}, {"schedule_id": photo["id"], "answer": upload_png(client, m)}])
    assert both.status_code == 201 and len(both.json()) == 3
    assert client.post("/api/equipment/forms", json=form_body(fields=[{"title": "Only optional", "value_type": "text", "required": False}]), headers=m).status_code == 201


def test_a_pending_time_in_counts_down_to_its_time_out_and_alerts_the_person_who_started_it(client, login, db, clock):
    from datetime import timedelta

    from sqlalchemy import select

    from app.models import Notification, User
    from app.services import alerts

    m, steward = login(MGR), login(STEWARD)
    point = make(client, m, db, "reheating")
    time_in = checks(point, "start")[0]
    assert time_in["max_open_minutes"] is None  # a time in has no limit of its own; the reheating time out allows an hour
    started = start(client, steward, point).json()
    clock.advance(minutes=50)
    entry = client.get("/api/monitoring/pending", headers=m).json()[0]
    assert (entry["minutes_open"], entry["limit_minutes"], entry["minutes_left"]) == (50, 60, 10)
    assert alerts.pending_time_outs(db, clock.now) == 0
    clock.advance(minutes=20)  # 70 minutes: past the one hour limit
    assert alerts.pending_time_outs(db, clock.now) > 0
    db.commit()
    db.expire_all()
    told = {db.get(User, n.user_id).email for n in db.scalars(select(Notification).where(Notification.kind == "time_out_missing"))}
    assert STEWARD in told and "manager@example.test" in told
    # the time out is recorded at its own real time, and the log shows how long the item was out
    done = finish(client, steward, point, started[0]["id"]).json()
    assert done[0]["open_minutes"] == 70


def test_every_item_defrosted_is_its_own_time_in_however_many_there_are_in_a_day(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "defrosting")
    first, second = start(client, m, point), start(client, m, point)
    assert first.status_code == 201 and second.status_code == 201  # the second item is not "already recorded for this time"
    assert len(client.get("/api/monitoring/pending", headers=m).json()) == 2


def test_a_two_step_log_can_have_a_time_in_at_several_times_a_day_and_each_waits_for_its_time_out(client, login, db, clock):
    m = login(MGR)
    point = client.post("/api/equipment/from-template", json={"template": "defrosting", "location_id": loc_id(db, "MK"), "times": ["09:00", "15:00"]}, headers=m).json()
    assert sorted(c["time_of_day"] for c in checks(point, "start")) == ["09:00:00", "15:00:00"] and len(checks(point, "finish")) == 2  # the time outs are kept once
    second = max(checks(point, "start"), key=lambda c: c["time_of_day"])
    lot = make_lot(point["location_id"])
    started = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": [{"schedule_id": second["id"], "value": 3, "lot_ids": [lot]}]})
    assert started.status_code == 201
    assert [p["start_reading_id"] for p in client.get("/api/monitoring/pending", headers=m).json()] == [started.json()[0]["id"]]  # not lost because it is not the first time in


def test_a_template_of_different_checks_at_different_times_keeps_them_together_at_each_time(client, login, db, clock):
    m = login(MGR)
    point = client.post("/api/equipment/from-template", json={"template": "goods_receiving", "location_id": loc_id(db, "MK"), "times": ["08:00", "14:00"]}, headers=m).json()
    assert sorted((c["stage"], c["time_of_day"]) for c in point["schedules"]) == [
        ("Delivery temperature", "08:00:00"), ("Delivery temperature", "14:00:00"),
        ("Labels, batch and expiry checked", "08:00:00"), ("Labels, batch and expiry checked", "14:00:00")]
    unchanged = client.post("/api/equipment/from-template", json={"template": "goods_receiving", "location_id": loc_id(db, "MK"), "times": ["10:00"]}, headers=m).json()
    assert sorted(c["time_of_day"] for c in unchanged["schedules"]) == ["10:00:00", "10:30:00"]  # the times it already has keep the template as it is


def test_a_two_step_log_with_no_set_time_is_started_when_an_item_goes_in(client, login, db, clock):
    m = login(MGR)
    point = client.post("/api/equipment/from-template", json={"template": "defrosting", "location_id": loc_id(db, "MK"), "on_demand": True}, headers=m).json()
    started = start(client, m, point)
    assert started.status_code == 201
    pending = client.get("/api/monitoring/pending", headers=m).json()
    assert [p["start_reading_id"] for p in pending] == [started.json()[0]["id"]]
    assert finish(client, m, point, started.json()[0]["id"]).status_code == 201



def test_defrosting_has_no_running_clock_whatever_time_an_item_was_given(client, login, db, clock):
    from app.models import Notification
    from sqlalchemy import select
    from app.services.alerts import run_alerts
    m = login(MGR)
    point = make(client, m, db, "defrosting")
    lot = lambda: make_lot(point["location_id"])  # noqa: E731

    def log(**extra):
        return client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": [
            {"schedule_id": c["id"], "value": -20, "lot_ids": [lot()], **extra} for c in checks(point, "start")]}).json()[0]["id"]

    standard, quick = log(), log(ready_after_minutes=120)
    limits = {p["start_reading_id"]: p["limit_minutes"] for p in client.get("/api/monitoring/pending", headers=m).json()}
    assert limits == {standard: None, quick: None}  # entries are written up after the work, so no deadline is counted
    clock.advance(hours=30)
    run_alerts(db, clock.now)
    db.commit()
    assert not list(db.scalars(select(Notification).where(Notification.kind == "time_out_missing")))


def test_a_time_in_can_name_the_food_in_words_when_it_was_not_received_as_a_lot(client, login, db, clock):
    m = login(MGR)
    point = make(client, m, db, "defrosting")
    time_in = checks(point, "start")
    none = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": [{"schedule_id": c["id"], "value": -20} for c in time_in]})
    assert none.status_code == 400 and "or type what it is" in none.json()["detail"]
    typed = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": [{"schedule_id": c["id"], "value": -20, "reference": "Chicken thighs, 2 trays", "comment": "Made in the kitchen, not a lot"} for c in time_in]})
    assert typed.status_code == 201 and typed.json()[0]["reference"] == "Chicken thighs, 2 trays"
    assert [p["item"] for p in client.get("/api/monitoring/pending", headers=m).json()] == ["Chicken thighs, 2 trays"]
    assert finish(client, m, point, typed.json()[0]["id"]).status_code == 201  # the time out follows it as usual


def test_a_defrosting_entry_can_be_given_the_time_it_was_really_done(client, login, db, clock):
    from datetime import timedelta
    from app import timeutil
    from app.models import TemperatureReading
    m = login(MGR)
    point = make(client, m, db, "defrosting")
    lot = make_lot(point["location_id"])
    clock.advance(hours=3)
    now = timeutil.utc_now()
    iso = lambda t: t.isoformat() + "Z"
    sched = checks(point, "start")[0]
    body = {"equipment_id": point["id"], "schedule_id": sched["id"], "value": -20, "lot_ids": [lot]}
    assert client.post("/api/monitoring/readings", headers=m, json={**body, "recorded_at": iso(now + timedelta(hours=1))}).status_code == 400   # not the future
    assert client.post("/api/monitoring/readings", headers=m, json={**body, "recorded_at": iso(now - timedelta(days=9))}).status_code == 400    # not long ago
    ok = client.post("/api/monitoring/readings", headers=m, json={**body, "recorded_at": iso(now - timedelta(hours=2))})
    assert ok.status_code == 201, ok.text
    assert db.get(TemperatureReading, ok.json()["id"]).recorded_at == now - timedelta(hours=2)


def test_a_cooling_time_in_can_come_from_a_cooking_record_and_keeps_the_link(client, login, db, clock):
    m = login(MGR)
    clock.set(2026, 3, 2, 8, 30)  # 12:30 local: the lunch cooking check is open
    cooking, cooling, reheat = make(client, m, db, "cooking"), make(client, m, db, "cooling"), make(client, m, db, "reheating")
    cook = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": cooking["id"], "readings": [
        {"schedule_id": cooking["schedules"][0]["id"], "value": 80, "reference": "Chicken curry", "food_type": "Poultry"}]})
    assert cook.status_code == 201, cook.json()
    cook = cook.json()[0]
    pick = client.get("/api/monitoring/cooked", headers=m).json()
    assert cook["reference"] == "Chicken curry · 2 Mar 2026 · #1"  # named with the day it was cooked and a number from the first step
    assert [(x["id"], x["reference"], x["cooling_started"]) for x in pick] == [(cook["id"], "Chicken curry · 2 Mar 2026 · #1", False)]
    time_in = checks(cooling, "start")
    bad = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": cooling["id"], "cooked_from_id": 99999, "readings": [{"schedule_id": c["id"], "value": 70} for c in time_in]})
    assert bad.status_code == 400 and "Cooking log" in bad.json()["detail"]
    made = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": cooling["id"], "cooked_from_id": cook["id"], "readings": [{"schedule_id": c["id"], "value": 70} for c in time_in]})
    assert made.status_code == 201
    first = made.json()[0]
    assert first["reference"] == cook["reference"] and first["cooked_from_id"] == cook["id"]  # the same label, not a new one
    assert first["cooked_from"]["value"] == 80 and first["cooked_from"]["reference"] == cook["reference"] and first["cooked_from"]["kind"] == "Cooking"
    assert client.get("/api/monitoring/cooked", headers=m).json()[0]["cooling_started"] is True
    assert [b["label"] for b in client.get("/api/monitoring/batches", headers=m).json()] == [first["reference"]]  # reheating picks the same label
    wrong = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": reheat["id"], "cooked_from_id": cook["id"], "readings": [{"schedule_id": c["id"], "value": 5, "reference": "x"} for c in checks(reheat, "start")]})
    assert wrong.status_code == 400


def cook_it(client, m, cooking, name, value=80, which=0):
    made = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": cooking["id"], "readings": [
        {"schedule_id": cooking["schedules"][which]["id"], "value": value, "reference": name, "food_type": "Poultry"}]})
    assert made.status_code == 201, made.text
    return made.json()[0]


def test_a_dish_is_named_with_the_day_and_a_number_at_cooking_and_cooling_keeps_the_cooking_day(client, login, db, clock):
    m = login(MGR)
    clock.set(2026, 3, 2, 14, 30)  # lunch cooking check open
    cooking, cooling = make(client, m, db, "cooking"), make(client, m, db, "cooling")
    first = cook_it(client, m, cooking, "Tomato sauce")
    second = cook_it(client, m, cooking, "tomato sauce", 82, which=1)  # the dinner check, the same dish again
    assert first["reference"] == "Tomato sauce · 2 Mar 2026 · #1" and second["reference"].endswith("#2")  # two batches the same day are told apart from the start
    clock.set(2026, 3, 3, 1, 0)  # cooled after midnight, local time is the next day
    time_in = [{"schedule_id": c["id"], "value": 70} for c in checks(cooling, "start")]
    cooled = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": cooling["id"], "cooked_from_id": first["id"], "readings": time_in}).json()[0]
    assert cooled["reference"] == "Tomato sauce · 2 Mar 2026 · #1"  # the day it was cooked, not the day it was cooled


def test_reheating_and_defrosting_join_the_cooled_batch_by_a_link_and_the_trace_lists_every_step(client, login, db, clock):
    m = login(MGR)
    clock.set(2026, 3, 2, 8, 30)
    cooking, cooling, reheat, defrost = (make(client, m, db, k) for k in ("cooking", "cooling", "reheating", "defrosting"))
    cook = cook_it(client, m, cooking, "Tomato sauce")
    start = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": cooling["id"], "cooked_from_id": cook["id"], "readings": [{"schedule_id": c["id"], "value": 70} for c in checks(cooling, "start")]}).json()[0]
    clock.advance(minutes=90)
    assert finish(client, m, cooling, start["id"]).status_code == 201
    label = start["reference"]
    batch = client.get("/api/monitoring/batches", headers=m).json()[0]
    assert batch["reading_id"] == start["id"]
    clock.advance(hours=24)
    linked = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": reheat["id"], "cooked_from_id": batch["reading_id"], "readings": [{"schedule_id": c["id"], "value": 4, "reference": label} for c in checks(reheat, "start")]})
    assert linked.status_code == 201, linked.text
    assert linked.json()[0]["cooked_from_id"] == start["id"] and linked.json()[0]["cooked_from"]["kind"] == "Cooling"
    clock.advance(minutes=30)
    hot = [{"schedule_id": c["id"], "value": 80} for c in checks(reheat, "finish")]
    assert client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": reheat["id"], "start_reading_id": linked.json()[0]["id"], "readings": hot}).status_code == 201
    clock.advance(hours=3)
    typed = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": reheat["id"], "readings": [{"schedule_id": c["id"], "value": 4, "reference": label.upper()} for c in checks(reheat, "start")]}).json()[0]
    assert typed["cooked_from_id"] == start["id"]  # a typed name that is exactly the batch joins it too
    wrong = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": reheat["id"], "cooked_from_id": cook["id"], "readings": [{"schedule_id": c["id"], "value": 4, "reference": "x"} for c in checks(reheat, "start")]})
    assert wrong.status_code == 400 and "Cooling log" in wrong.json()["detail"]
    trace = client.get("/api/monitoring/batch-trace", params={"label": label, "location_id": cooling["location_id"]}, headers=m).json()
    order = [(x["kind"], x["phase"]) for x in trace["steps"]]
    assert [a for i, a in enumerate(order) if i == 0 or a != order[i - 1]] == [("Cooking", None), ("Cooling", "start"), ("Cooling", "finish"), ("Reheating", "start"), ("Reheating", "finish"), ("Reheating", "start")]
    assert trace["summary"]["cooked"] and trace["summary"]["cooled"] and trace["summary"]["reheated"] == 2 and trace["summary"]["failed"] == 0
    assert all(x["recorded_by_name"] for x in trace["steps"])
    assert client.get("/api/monitoring/batch-trace", params={"label": "nothing", "location_id": cooling["location_id"]}, headers=m).json()["steps"] == []


def test_the_unlinked_list_finds_a_reheat_that_joined_no_cooled_batch_and_suggests_the_close_one(client, login, db, clock):
    m = login(MGR)
    clock.set(2026, 3, 2, 8, 30)
    cooking, cooling, reheat = (make(client, m, db, k) for k in ("cooking", "cooling", "reheating"))
    cook = cook_it(client, m, cooking, "Tomato sauce")
    start = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": cooling["id"], "cooked_from_id": cook["id"], "readings": [{"schedule_id": c["id"], "value": 70} for c in checks(cooling, "start")]}).json()[0]
    clock.advance(hours=24)
    typo = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": reheat["id"], "readings": [{"schedule_id": c["id"], "value": 4, "reference": "Tomatto sauce"} for c in checks(reheat, "start")]})
    assert typo.status_code == 201, typo.text
    loc = cooling["location_id"]
    rows = client.get("/api/monitoring/unlinked", params={"location_id": loc}, headers=m).json()
    assert [(x["reference"], x["maybe"], x["maybe_id"], x["kind"]) for x in rows] == [("Tomatto sauce", start["reference"], start["id"], "Reheating")] and rows[0]["recorded_by_name"]
    clock.advance(hours=3)
    linked = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": reheat["id"], "cooked_from_id": start["id"], "readings": [{"schedule_id": c["id"], "value": 4, "reference": start["reference"]} for c in checks(reheat, "start")]})
    assert linked.status_code == 201, linked.text
    assert [x["reference"] for x in client.get("/api/monitoring/unlinked", params={"location_id": loc}, headers=m).json()] == ["Tomatto sauce"]  # a linked one is not listed


def test_a_time_in_goes_for_approval_only_together_with_its_time_out(client, login, db, clock):
    m, steward, sup = login(MGR), login(STEWARD), login("sup.mk@example.test")
    point = make(client, m, db, "defrosting")
    started = start(client, steward, point).json()
    ids = [r["id"] for r in started]
    queue = lambda h: [r["id"] for r in client.get("/api/approvals", headers=h).json()["readings"]]
    assert not set(ids) & set(queue(sup))                                              # an open time in is not up for approval
    shown = {r["id"]: r for r in client.get("/api/monitoring/readings", headers=m).json()["items"]}
    assert all(shown[i]["waiting_for_time_out"] for i in ids)
    blocked = client.post(f"/api/monitoring/readings/{ids[0]}/review", headers=sup)
    assert blocked.status_code == 409 and "time out" in blocked.json()["detail"]
    assert client.post("/api/monitoring/readings/review", json={"reading_ids": ids}, headers=sup).json() == {"reviewed": 0, "skipped": len(ids)}
    done = finish(client, steward, point, ids[0])
    assert done.status_code == 201
    both = set(ids) | {r["id"] for r in done.json()}
    assert both <= set(queue(sup))                                                      # now the time in and the time out are both up for approval
    shown = {r["id"]: r for r in client.get("/api/monitoring/readings", headers=m).json()["items"]}
    assert not any(shown[i]["waiting_for_time_out"] for i in ids)
    assert client.post("/api/monitoring/readings/review", json={"reading_ids": sorted(both)}, headers=sup).json()["reviewed"] == len(both)


def test_a_reheating_time_in_and_time_out_can_be_given_as_they_really_were(client, login, db, clock):
    from datetime import timedelta
    from app import timeutil
    from app.models import TemperatureReading
    m = login(MGR)
    clock.set(2026, 3, 2, 8, 30)
    cooking, cooling, reheat = (make(client, m, db, k) for k in ("cooking", "cooling", "reheating"))
    cook = cook_it(client, m, cooking, "Tomato sauce")
    started = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": cooling["id"], "cooked_from_id": cook["id"], "readings": [{"schedule_id": c["id"], "value": 70} for c in checks(cooling, "start")]}).json()[0]
    clock.advance(minutes=90)
    assert finish(client, m, cooling, started["id"]).status_code == 201
    batch = client.get("/api/monitoring/batches", headers=m).json()[0]
    clock.advance(hours=24)
    now = timeutil.utc_now()
    iso = lambda t: t.isoformat() + "Z"
    time_in = now - timedelta(hours=2)
    first = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": reheat["id"], "cooked_from_id": batch["reading_id"], "readings": [
        {"schedule_id": c["id"], "value": 4, "reference": batch["label"], "recorded_at": iso(time_in)} for c in checks(reheat, "start")]})
    assert first.status_code == 201, first.text
    assert db.get(TemperatureReading, first.json()[0]["id"]).recorded_at == time_in
    out = checks(reheat, "finish")[0]
    body = {"equipment_id": reheat["id"], "start_reading_id": first.json()[0]["id"]}
    early = client.post("/api/monitoring/readings/batch", headers=m, json={**body, "readings": [{"schedule_id": out["id"], "value": 78, "recorded_at": iso(time_in - timedelta(minutes=30))}]})
    assert early.status_code == 400 and "after the time in" in early.json()["detail"]  # not before the time in
    ok = client.post("/api/monitoring/readings/batch", headers=m, json={**body, "readings": [{"schedule_id": out["id"], "value": 78, "recorded_at": iso(time_in + timedelta(minutes=50))}]})
    assert ok.status_code == 201, ok.text
    assert db.get(TemperatureReading, ok.json()[0]["id"]).recorded_at == time_in + timedelta(minutes=50)
    chiller = make(client, m, db, "chiller")
    refused = client.post("/api/monitoring/readings", headers=m, json={"equipment_id": chiller["id"], "schedule_id": chiller["schedules"][0]["id"], "value": 3, "recorded_at": iso(now - timedelta(hours=1))})
    assert refused.status_code == 400 and "reheating" in refused.json()["detail"]  # other logs keep their running clock
