import pytest
from app import timeutil
from datetime import datetime, timedelta
from .helpers import MGR, SUP
from .test_traceability import LOTS, butcher, food, part, receive, rule


def setup(client, login, db):
    m, sup = login(MGR), login(SUP)
    item = food(client, m)
    for condition, hours in (("chilled_raw", 48), ("vacuum_chilled", 24), ("frozen", 2000), ("thawed", 24)):
        rule(client, m, condition=condition, hours=hours)
    cook = butcher(client, db, m)
    lot = receive(client, sup, db, item, expiry_on="2026-12-10", qty=10, unit="kg").json()
    child = client.post(f"{LOTS}/{lot['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=200, unit="g", count=2)]}).json()["lots"][0]
    return m, sup, cook, lot, child


def fix(client, h, child, **over):
    return client.put(f"{LOTS}/{child['id']}/portion", headers=h, json={"condition": "vacuum_chilled", "qty": child["qty"], "unit": child["unit"], "pack_count": child["pack_count"], "note": child["note"],
                                                                         "reason": "Storage was chosen by mistake", **over})


def test_a_manager_corrects_a_portions_storage_and_its_use_by_follows_the_shelf_life_rule(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    assert child["condition"] == "frozen"
    done = fix(client, m, child)
    assert done.status_code == 200, done.text
    got = done.json()
    assert got["condition"] == "vacuum_chilled" and got["use_by"] != child["use_by"]
    from sqlalchemy import select
    from app.models import LotEvent
    assert any("Corrected (storage)" in e.detail for e in db.scalars(select(LotEvent).where(LotEvent.lot_id == child["id"])))


def test_only_a_manager_can_correct_a_portion_and_a_reason_is_needed(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    assert fix(client, sup, child).status_code == 403
    assert fix(client, m, child, reason="x").status_code == 422


def test_a_delivery_is_not_corrected_here_and_thawed_food_cannot_be_stored_again(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    assert client.put(f"{LOTS}/{lot['id']}/portion", headers=m, json={"condition": "frozen", "pack_count": 1, "reason": "wrong place"}).status_code == 409
    frozen_lot = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="F1", temp_c=-19, expiry_on="2026-12-10").json()
    assert client.post(f"{LOTS}/{frozen_lot['id']}/thaw", headers=cook, json={"temp_c": -20}).status_code == 200
    thawed = client.post(f"{LOTS}/{frozen_lot['id']}/split", headers=cook, json={"parts": [part(condition="thawed")]}).json()["lots"][0]
    assert fix(client, m, thawed, condition="frozen").status_code == 409
    assert fix(client, m, thawed, condition="vacuum_chilled").status_code == 409


def test_a_portion_cut_into_further_portions_or_used_up_can_no_longer_be_corrected(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    client.post(f"{LOTS}/{child['id']}/thaw", headers=cook, json={"temp_c": -20})                       # a portion is defrosted before it is cut again
    assert client.post(f"{LOTS}/{child['id']}/split", headers=cook, json={"parts": [part(condition="thawed")]}).status_code == 201
    assert fix(client, m, child).status_code == 409
    other = client.post(f"{LOTS}/{lot['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=200, unit="g", count=2)]}).json()["lots"][0]
    assert client.post(f"{LOTS}/{other['id']}/status", headers=m, json={"status": "used_up"}).status_code == 200
    assert fix(client, m, other).status_code == 409


def test_deliveries_and_portions_are_listed_apart_newest_first(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    fish = food(client, m, name="Sea bass", group="seafood")
    rule(client, m, group="seafood", condition="chilled_raw", hours=48)
    receive(client, sup, db, fish, supplier_lot="S1", origin=None)
    got = client.get(f"{LOTS}?kind=received&size=50", headers=m).json()
    assert {x["kind"] for x in got["items"]} == {"received"}
    ids = [x["id"] for x in got["items"]]
    assert ids == sorted(ids, reverse=True)
    parts = client.get(f"{LOTS}?kind=portion", headers=m).json()
    assert parts["total"] == 1 and parts["items"][0]["id"] == child["id"]
    assert next(x for x in got["items"] if x["id"] == lot["id"])["balance"] is not None


def test_thawing_records_the_going_in_temperature_and_finishing_checks_the_core_temperature(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="F2", temp_c=-19, expiry_on="2026-12-10").json()
    thaw = f"{LOTS}/{frozen['id']}/thaw"
    assert client.post(thaw, headers=cook, json={}).status_code == 422                       # a temperature is needed, as at the defrosting log's time in
    warm = client.post(thaw, headers=cook, json={"temp_c": -10})
    assert warm.status_code == 200 and warm.json()["condition"] == "thawed" and "outside" in warm.json()["warnings"][0]
    done = f"{LOTS}/{frozen['id']}/defrosted"
    assert client.post(done, headers=cook, json={"fully_defrosted": False, "temp_c": 1}).json()["completed"] is False   # not yet: it can be checked again
    assert client.post(done, headers=cook, json={"fully_defrosted": True, "temp_c": -3}).json()["completed"] is False    # still frozen inside
    hot = client.post(done, headers=cook, json={"fully_defrosted": True, "temp_c": 9}).json()
    assert hot["completed"] is True and hot["status"] == "on_hold" and "above" in hot["warnings"][0]
    assert client.post(done, headers=cook, json={"fully_defrosted": True, "temp_c": 3}).status_code == 409   # finished once
    assert client.get(f"{LOTS}/{frozen['id']}", headers=m).json()["defrost"]["finished_at"]
    assert client.post(f"{LOTS}/{lot['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3}).status_code == 409  # never thawed here


def test_a_good_defrost_finishes_without_warnings_and_the_limits_follow_the_defrosting_point(client, login, db, clock):
    from app.models import EquipmentSchedule
    m, sup, cook, lot, child = setup(client, login, db)
    from .test_two_step_logs import make
    point = make(client, m, db, "defrosting")
    for sched in db.query(EquipmentSchedule).filter(EquipmentSchedule.equipment_id == point["id"], EquipmentSchedule.value_type == "number", EquipmentSchedule.phase == "finish"):
        sched.max_value = 4
    db.commit()
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="F3", temp_c=-19, expiry_on="2026-12-10").json()
    assert client.get(f"{LOTS}/{frozen['id']}", headers=m).json()["defrost"]["limits"]["out_max"] == 4
    ok = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20}).json()
    assert ok["warnings"] == []
    end = client.post(f"{LOTS}/{frozen['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 4.5}).json()
    assert end["status"] == "on_hold"                                                          # 4.5 is over this point's own 4 degree limit


def test_the_trace_report_opens_with_the_chain_of_events_in_order(client, login, db, clock, tmp_path):
    import shutil
    import subprocess
    if not shutil.which("pdftotext"):
        pytest.skip("poppler-utils (pdftotext) is not installed")
    m, sup, cook, lot, child = setup(client, login, db)
    pdf = client.get(f"{LOTS}/{child['id']}/trace/export", headers=m)
    assert pdf.status_code == 200
    path = tmp_path / "t.pdf"
    path.write_bytes(pdf.content)
    text = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True).stdout
    assert "Chain of events" in text and "Every event in order" in text
    assert text.index("Received B2610") < text.index("Portioned B2610")
    assert text.index("Chain of events") < text.index("Came from")


def test_lots_can_be_listed_by_storage_chilled_frozen_or_thawed(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="FZ9", temp_c=-19, expiry_on="2026-12-10").json()
    assert {x["id"] for x in client.get(f"{LOTS}?kind=received&storage=frozen", headers=m).json()["items"]} == {frozen["id"]}
    assert {x["id"] for x in client.get(f"{LOTS}?kind=received&storage=chilled", headers=m).json()["items"]} == {lot["id"]}
    assert {x["id"] for x in client.get(f"{LOTS}?kind=portion&storage=frozen", headers=m).json()["items"]} == {child["id"]}
    assert client.get(f"{LOTS}?storage=thawed", headers=m).json()["total"] == 0


def test_thawing_part_of_a_lot_splits_that_amount_off_as_its_own_thawed_lot_and_the_rest_stays_frozen(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="PR12", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    thaw = f"{LOTS}/{frozen['id']}/thaw"
    assert client.post(thaw, headers=cook, json={"temp_c": -20, "qty": 13}).status_code == 409              # more than the lot holds
    part_thaw = client.post(thaw, headers=cook, json={"temp_c": -20, "qty": 6})
    assert part_thaw.status_code == 200, part_thaw.text
    got = part_thaw.json()
    assert got["partial"] is True and got["kind"] == "portion" and got["condition"] == "thawed" and got["qty"] == 6 and got["code"].startswith(frozen["code"] + "-")
    parent = client.get(f"{LOTS}/{frozen['id']}", headers=m).json()
    assert parent["lot"]["condition"] == "frozen" and parent["balance"]["left"] == 6 and parent["balance"]["portioned"] == 6
    assert client.post(f"{LOTS}/{got['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3}).json()["completed"] is True   # the thawed part finishes on its own
    rest = client.post(thaw, headers=cook, json={"temp_c": -20, "qty": 6})                                     # the rest, whole: the lot itself is thawed
    assert rest.status_code == 200 and rest.json()["partial"] is False and rest.json()["condition"] == "thawed"
    plain = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="NQ1", temp_c=-19, expiry_on="2026-12-10").json()
    assert client.post(f"{LOTS}/{plain['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 2}).status_code == 409   # no recorded quantity: whole only


def test_manager_can_late_enter_that_a_portion_was_thawed_before_it_was_cut(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = lot  # chilled delivery, frozen in-house
    portion = client.post(f"{LOTS}/{frozen['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=200, unit="g", count=2)]}).json()["lots"][0]
    clock.advance(hours=3)
    url = f"{LOTS}/{portion['id']}/portion"
    base = {"condition": "thawed", "reason": "prawns defrosted but not logged"}
    assert client.put(url, headers=m, json=base).status_code == 409                                  # needs the time
    assert client.put(url, headers=m, json={**base, "thawed_at": "2099-01-01T00:00:00Z"}).status_code == 400
    ok = client.put(url, headers=m, json={**base, "thawed_at": timeutil_now_iso()})
    assert ok.status_code == 200, ok.text
    got = client.get(f"{LOTS}/{portion['id']}", headers=m).json()
    assert got["lot"]["condition"] == "thawed" and got["lot"]["thawed_at"]
    assert any("Late entry" in e["detail"] for e in got["timeline"])
    assert client.get(f"{LOTS}/{frozen['id']}", headers=m).json()["lot"]["condition"] == "chilled_raw"


def timeutil_now_iso():
    from app import timeutil
    return (timeutil.utc_now() - timedelta(minutes=5)).isoformat() + "Z"


def test_portioning_temperature_is_judged_against_the_lot_being_cut_not_the_shelf_it_goes_to(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    chilled = receive(client, sup, db, lot["food_item_id"], condition="chilled_raw", supplier_lot="SB1", temp_c=3, qty=10, unit="kg", expiry_on="2026-03-10").json()
    made = client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 3.8, "parts": [part(condition="frozen", size=200, unit="g", count=2)]})
    assert made.status_code == 201 and made.json()["lots"][0]["status"] == "active"               # cut at 3.8 C, then frozen: fine
    warm = client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 9, "parts": [part(condition="frozen", size=200, unit="g", count=1)]})
    assert warm.json()["lots"][0]["status"] == "on_hold"                                          # too warm for chilled food while cut


def test_a_portion_frozen_again_after_defrosting_is_flagged_as_possible_refreezing(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="RF1", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-30").json()
    client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20})
    client.post(f"{LOTS}/{frozen['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3})
    again = client.post(f"{LOTS}/{frozen['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=200, unit="g", count=2)]}).json()["lots"][0]
    assert again["refrozen"] is True and frozen["refrozen"] is False
    expected = timeutil.utc_now() + timedelta(hours=2000)                                                   # the frozen shelf life (2000 h here) counts from now, not the 24 h defrosted one
    assert abs(datetime.fromisoformat(again["use_by"].rstrip("Z")) - expected.replace(tzinfo=None)) < timedelta(minutes=2)
    assert any("possible refreezing" in e["detail"] for e in client.get(f"{LOTS}/{again['id']}", headers=m).json()["timeline"])
    chilled = receive(client, sup, db, lot["food_item_id"], condition="chilled_raw", supplier_lot="RF2", temp_c=3, expiry_on="2026-03-10").json()
    fresh = client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="frozen", size=200, unit="g", count=1)]}).json()["lots"][0]
    assert fresh["refrozen"] is False                                                             # chilled then frozen once is normal


def test_thawing_and_finishing_from_the_lot_also_fill_the_defrosting_log(client, login, db, clock):
    from app.models import ReadingLot, TemperatureReading
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="DL1", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    first = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20})
    assert first.json()["monitoring"]["recorded"] is False and "No Defrosting" in first.json()["monitoring"]["note"]    # no point set up: the lot still thaws
    from .test_two_step_logs import make
    make(client, m, db, "defrosting")
    other = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="DL2", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    part = client.post(f"{LOTS}/{other['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 5}).json()
    assert part["monitoring"]["recorded"] is True, part["monitoring"]
    start = db.get(TemperatureReading, part["monitoring"]["reading_id"])
    assert float(start.value) == -20 and start.reference == part["code"]
    assert db.query(ReadingLot).filter_by(reading_id=start.id, lot_id=part["id"]).count() == 1
    end = client.post(f"{LOTS}/{part['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3}).json()
    assert end["monitoring"]["recorded"] is True, end["monitoring"]
    finish = db.get(TemperatureReading, end["monitoring"]["reading_id"])
    assert finish.start_reading_id == start.id and float(finish.value) == 3
    unfinished = client.post(f"{LOTS}/{other['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 7}).json()
    assert client.post(f"{LOTS}/{unfinished['id']}/defrosted", headers=cook, json={"fully_defrosted": False, "temp_c": 1}).json()["monitoring"] is None   # not finished: no time out yet


def test_thaw_can_be_entered_late_with_an_optional_time_out_and_a_missed_defrost_can_be_corrected(client, login, db, clock):
    from datetime import timedelta
    from app import timeutil
    from app.models import TemperatureReading
    from .test_two_step_logs import make
    m, sup, cook, lot, child = setup(client, login, db)
    make(client, m, db, "defrosting")
    iso = lambda t: t.isoformat() + "Z"
    clock.advance(hours=10)
    now = timeutil.utc_now()
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="LT1", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    clock.advance(hours=1)
    now = timeutil.utc_now()
    bad = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20, "started_at": iso(now + timedelta(hours=1))})
    assert bad.status_code == 400
    got = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20, "started_at": iso(now - timedelta(minutes=40)), "finished_at": iso(now - timedelta(minutes=5)), "core_temp_c": 3})
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["thawed_at"].startswith(iso(now - timedelta(minutes=40))[:16]) and body["finish"]["completed"] is True and body["monitoring"]["recorded"] is True
    assert client.get(f"{LOTS}/{frozen['id']}", headers=m).json()["defrost"]["finished_at"]
    assert client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20, "finished_at": iso(now)}).status_code == 422     # a time out needs its temperature
    other = lot
    portion = client.post(f"{LOTS}/{other['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=200, unit="g", count=2)]}).json()["lots"][0]
    clock.advance(hours=1)
    now = timeutil.utc_now()
    fix = client.put(f"{LOTS}/{portion['id']}/portion", headers=m, json={"condition": "thawed", "reason": "prawns defrosted, missed", "thawed_at": iso(now - timedelta(minutes=30)),
                                                                           "thaw_temp_c": -18, "defrost_finished_at": iso(now - timedelta(minutes=2)), "defrost_core_temp_c": 2})
    assert fix.status_code == 200, fix.text
    assert fix.json()["notes"] and any("log" in n for n in fix.json()["notes"])
    readings = db.query(TemperatureReading).filter(TemperatureReading.reference == portion["code"]).count()
    assert readings >= 1


def test_the_dashboard_list_shows_lots_still_defrosting_until_finished(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="DD1", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    assert client.get(f"{LOTS}/defrosting", headers=m).json()["total"] == 0
    client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20})
    clock.advance(hours=2)
    got = client.get(f"{LOTS}/defrosting", headers=m).json()
    assert got["total"] == 1 and got["items"][0]["minutes"] == 120
    client.post(f"{LOTS}/{frozen['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3})
    assert client.get(f"{LOTS}/defrosting", headers=m).json()["total"] == 0


def test_live_and_history_views_keep_used_up_and_discarded_lots_apart(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    other = receive(client, sup, db, lot["food_item_id"], supplier_lot="HI1", temp_c=3, expiry_on="2026-03-10").json()
    assert client.post(f"{LOTS}/{other['id']}/status", headers=m, json={"status": "used_up"}).status_code == 200
    live = {x["id"] for x in client.get(f"{LOTS}?kind=received&status=live&size=50", headers=m).json()["items"]}
    history = {x["id"] for x in client.get(f"{LOTS}?kind=received&status=history&size=50", headers=m).json()["items"]}
    assert other["id"] in history and other["id"] not in live and lot["id"] in live and lot["id"] not in history


def test_recording_the_defrosting_log_directly_defrosts_and_finishes_the_lot_too(client, login, db, clock):
    from .test_two_step_logs import make, checks
    m, sup, cook, lot, child = setup(client, login, db)
    point = make(client, m, db, "defrosting")
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="LG1", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    start = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": [{"schedule_id": c["id"], "value": -20, "lot_ids": [frozen["id"]]} for c in checks(point, "start")]})
    assert start.status_code == 201, start.text
    got = client.get(f"{LOTS}/{frozen['id']}", headers=m).json()
    assert got["lot"]["condition"] == "thawed" and got["lot"]["thawed_at"] and not got["defrost"]["finished_at"]          # the lot follows its log
    from .test_two_step_logs import finish
    end = finish(client, m, point, start.json()[0]["id"])
    assert end.status_code == 201, end.text
    assert client.get(f"{LOTS}/{frozen['id']}", headers=m).json()["defrost"]["finished_at"]


def test_defrosting_now_also_lists_open_log_entries_that_are_not_a_listed_lot(client, login, db, clock):
    from .test_two_step_logs import make, checks
    m, sup, cook, lot, child = setup(client, login, db)
    point = make(client, m, db, "defrosting")
    named = client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": [{"schedule_id": c["id"], "value": -20, "reference": "Prawns, shop-bought", "comment": "Bought in a shop, not a lot"} for c in checks(point, "start")]})
    assert named.status_code == 201, named.text
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="EN1", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": [{"schedule_id": c["id"], "value": -20, "lot_ids": [frozen["id"]]} for c in checks(point, "start")]})
    got = client.get(f"{LOTS}/defrosting", headers=m).json()
    assert [e["item"] for e in got["entries"]] == ["Prawns, shop-bought"]                           # the lot is listed once, as a lot
    assert [x["id"] for x in got["items"]] == [frozen["id"]] and "out_max" in got["items"][0]["limits"] and got["total"] == 2


def test_frozen_vacuum_packed_portions_keep_longer_and_opening_a_vacuum_pack_applies_the_open_limit(client, login, db, clock):
    from datetime import timedelta
    from app import timeutil
    m, sup, cook, lot, child = setup(client, login, db)
    rule(client, m, group="seafood", condition="frozen", hours=1440)
    rule(client, m, group="seafood", condition="frozen_vacuum", hours=4320)
    rule(client, m, group="seafood", condition="vacuum_chilled", hours=72)
    rule(client, m, group="seafood", condition="chilled_raw", hours=48)
    fish = food(client, m, name="Sea bass 2", group="seafood")
    chilled = receive(client, sup, db, fish, condition="chilled_raw", supplier_lot="VP1", temp_c=3, qty=10, unit="kg", expiry_on="2027-12-31").json()
    now = timeutil.utc_now()
    plain, vac = (client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="frozen", size=200, unit="g", count=1, vacuum_packed=v)]}).json()["lots"][0] for v in (False, True))
    from datetime import datetime
    delta = lambda x: round((datetime.fromisoformat(x["use_by"].replace("Z", "")) - now).total_seconds() / 3600)
    assert delta(plain) == 1440 and delta(vac) == 4320 and vac["vacuum_packed"] and vac["condition_label"] == "Frozen, vacuum packed" and not plain["vacuum_packed"]
    sealed = client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="vacuum_chilled", size=200, unit="g", count=1)]}).json()["lots"][0]
    assert delta(sealed) == 72
    clock.advance(hours=30)
    opened = client.post(f"{LOTS}/{sealed['id']}/open-pack", headers=cook)
    assert opened.status_code == 200, opened.text
    got = opened.json()
    assert got["condition"] == "chilled_raw" and delta(got) == 72                     # opened 30 h in: the 48 h open limit would end at 78 h, later than the 72 h it had, so the earlier stands
    rule(client, m, group="seafood", condition="chilled_raw", hours=12)
    second = client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="vacuum_chilled", size=200, unit="g", count=1)]}).json()["lots"][0]
    shorter = client.post(f"{LOTS}/{second['id']}/open-pack", headers=cook).json()
    assert delta(shorter) == 30 + 12                                                  # a shorter open limit takes over from the moment it is opened
    assert client.post(f"{LOTS}/{sealed['id']}/open-pack", headers=cook).status_code == 409   # nothing left to open


def test_a_portion_limited_by_the_supplier_date_says_so_on_its_label_and_in_the_lot(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    rule(client, m, group="seafood", condition="frozen", hours=2160)
    fish = food(client, m, name="Sea bass 3", group="seafood")
    short = receive(client, sup, db, fish, condition="chilled_raw", supplier_lot="LM1", temp_c=3, qty=10, unit="kg", expiry_on="2026-03-04").json()
    rule(client, m, group="seafood", condition="vacuum_chilled", hours=72)
    capped = client.post(f"{LOTS}/{short['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="vacuum_chilled", size=200, unit="g", count=1)]}).json()["lots"][0]
    assert capped["use_by_limited"] is True and short["use_by_limited"] is False                   # only portions are limited by the supplier's date
    frozen_now = client.post(f"{LOTS}/{short['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="frozen", size=200, unit="g", count=1)]}).json()["lots"][0]
    assert frozen_now["use_by_limited"] is False                                                   # frozen in-house: the in-house frozen shelf life, not the supplier's chilled date
    long = receive(client, sup, db, fish, condition="chilled_raw", supplier_lot="LM2", temp_c=3, qty=10, unit="kg", expiry_on="2027-12-31").json()
    free = client.post(f"{LOTS}/{long['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="frozen", size=200, unit="g", count=1)]}).json()["lots"][0]
    assert free["use_by_limited"] is False
    from app.services.labels import _facts
    assert any("(limits use-by)" in line for line in _facts({"code": "X", "expiry": "05 Mar 2026", "expiry_limits": True}))
    assert not any("limits" in line for line in _facts({"code": "X", "expiry": "05 Mar 2026"}))


def test_a_manager_can_correct_a_portions_dates_but_not_push_the_use_by_past_the_limits(client, login, db, clock):
    from datetime import datetime, timedelta
    from app import timeutil
    m, sup, cook, lot, child = setup(client, login, db)
    url = f"{LOTS}/{child['id']}/portion"
    base = {"condition": "vacuum_chilled", "reason": "dates were wrong"}              # a chilled portion: the supplier's date and the parent's use-by limit it
    got = client.get(f"{LOTS}/{child['id']}", headers=m).json()["lot"]
    assert client.put(url, headers=m, json={**base, "produced_on": "2026-03-10", "expiry_on": "2026-03-05"}).status_code == 400          # expiry before production
    ok = client.put(url, headers=m, json={**base, "produced_on": "2026-03-01", "expiry_on": "2026-03-04"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["expiry_on"] == "2026-03-04" and ok.json()["produced_on"] == "2026-03-01"
    cap = datetime.fromisoformat(ok.json()["use_by"].replace("Z", ""))
    later = (cap + timedelta(days=2)).isoformat() + "Z"
    assert client.put(url, headers=m, json={**base, "use_by": later}).status_code == 400                                                  # not past the supplier's date / parent
    earlier = (timeutil.utc_now() + timedelta(hours=5)).isoformat() + "Z"
    hand = client.put(url, headers=m, json={**base, "use_by": earlier})
    assert hand.status_code == 200, hand.text
    assert hand.json()["use_by"].startswith(earlier[:16])
    assert client.put(url, headers=m, json={**base, "use_by": "2020-01-01T00:00:00Z"}).status_code == 400                                 # already past
    events = [e["detail"] for e in client.get(f"{LOTS}/{child['id']}", headers=m).json()["timeline"]]
    assert any("use-by set by hand" in e for e in events) and any("expiry date" in e for e in events)


def test_chilled_food_frozen_in_house_follows_the_frozen_shelf_life_not_the_supplier_date(client, login, db, clock):
    from datetime import datetime
    from app import timeutil
    m, sup, cook, lot, child = setup(client, login, db)
    rule(client, m, group="seafood", condition="frozen", hours=1440)
    fish = food(client, m, name="Salmon", group="seafood")
    chilled = receive(client, sup, db, fish, condition="chilled_raw", supplier_lot="SA1", temp_c=3, qty=10, unit="kg", expiry_on="2026-03-04").json()
    now = timeutil.utc_now()
    delta = lambda x: round((datetime.fromisoformat(x["use_by"].replace("Z", "")) - now).total_seconds() / 3600)
    frozen = client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="frozen", size=200, unit="g", count=1)]}).json()["lots"][0]
    assert delta(frozen) == 1440                                                                   # the supplier's chilled date no longer limits it
    later = client.put(f"{LOTS}/{frozen['id']}/portion", headers=m, json={"condition": "frozen", "reason": "check"})
    assert later.status_code == 200 and delta(later.json()) == 1440                                # a correction keeps the frozen shelf life


def test_a_hand_set_use_by_on_a_freshly_frozen_portion_cannot_pass_the_frozen_shelf_life(client, login, db, clock):
    from datetime import timedelta
    from app import timeutil
    m, sup, cook, lot, child = setup(client, login, db)
    rule(client, m, group="seafood", condition="frozen", hours=1440)
    fish = food(client, m, name="Salmon 2", group="seafood")
    chilled = receive(client, sup, db, fish, condition="chilled_raw", supplier_lot="SA2", temp_c=3, qty=10, unit="kg", expiry_on="2026-03-04").json()
    frozen = client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="frozen", size=200, unit="g", count=1)]}).json()["lots"][0]
    url = f"{LOTS}/{frozen['id']}/portion"
    base = {"condition": "frozen", "reason": "checking"}
    assert client.put(url, headers=m, json={**base, "use_by": (timeutil.utc_now() + timedelta(days=90)).isoformat() + "Z"}).status_code == 400   # past the frozen shelf life
    assert client.put(url, headers=m, json={**base, "use_by": (timeutil.utc_now() + timedelta(days=30)).isoformat() + "Z"}).status_code == 200


def test_the_defrosted_view_lists_whole_lots_and_parts_with_their_times_and_the_received_list_counts_them(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="DV1", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-10").json()
    big = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="DV2", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20})
    partial = client.post(f"{LOTS}/{big['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 5}).json()
    clock.advance(hours=1)
    client.post(f"{LOTS}/{whole['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3})
    got = client.get(f"{LOTS}/defrosted", headers=m).json()
    by = {x["id"]: x for x in got["items"]}
    assert got["total"] == 2 and set(by) == {whole["id"], partial["id"]}
    assert by[whole["id"]]["finished_at"] and "core 3" in by[whole["id"]]["finish_note"] and by[whole["id"]]["from_lot"] is None
    assert by[partial["id"]]["finished_at"] is None and by[partial["id"]]["minutes"] == 60 and by[partial["id"]]["from_lot"] == big["code"]
    assert [x["id"] for x in client.get(f"{LOTS}/defrosted?state=progress", headers=m).json()["items"]] == [partial["id"]]
    assert [x["id"] for x in client.get(f"{LOTS}/defrosted?state=finished", headers=m).json()["items"]] == [whole["id"]]
    received = {x["id"]: x for x in client.get(f"{LOTS}?kind=received&size=50", headers=m).json()["items"]}
    assert received[big["id"]]["portion_count"] == 1 and received[big["id"]]["defrosted_parts"] == 1 and received[whole["id"]]["portion_count"] == 0


def test_the_bulk_fix_script_extends_old_capped_freezing_portions_only_on_apply(client, login, db, clock):
    from sqlalchemy import select
    from app import timeutil
    from app.models import Lot, LotEvent
    from scripts.recalc_freezing_use_by import run
    m, sup, cook, lot, child = setup(client, login, db)
    rule(client, m, group="seafood", condition="frozen", hours=1440)
    fish = food(client, m, name="Salmon", group="seafood")
    chilled = receive(client, sup, db, fish, condition="chilled_raw", supplier_lot="BF1", temp_c=3, qty=10, unit="kg", expiry_on="2026-03-04").json()
    made = client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="frozen", size=200, unit="g", count=1) for _ in range(3)]}).json()["lots"]
    old, hand, shorter = (db.get(Lot, x["id"]) for x in made)
    old.use_by = old.created_at + timedelta(days=2)                      # what the old rule gave: capped by the supplier's chilled date
    hand.use_by = hand.created_at + timedelta(days=2)
    db.add(LotEvent(lot_id=hand.id, kind="edit", detail="Corrected by hand", user_id=hand.created_by, at=timeutil.utc_now()))
    shorter.use_by = shorter.created_at + timedelta(days=90)             # already longer than the rule: left alone
    db.commit()
    lines = []
    changes, skipped = run(db, apply=False, out=lines.append)
    assert [c[0].id for c in changes] == [old.id] and {s[0].id for s in skipped} == {hand.id, shorter.id}
    assert db.get(Lot, old.id).use_by == old.created_at + timedelta(days=2) and "Dry run" in lines[-1]
    run(db, apply=True, out=lines.append)
    db.expire_all()
    assert db.get(Lot, old.id).use_by == old.created_at + timedelta(hours=1440)
    assert db.get(Lot, hand.id).use_by == hand.created_at + timedelta(days=2)
    assert any("recalculated" in e.detail for e in db.scalars(select(LotEvent).where(LotEvent.lot_id == old.id)))
    assert run(db, apply=False, out=lambda _: None)[0] == []             # a second run finds nothing left to fix


def test_a_frozen_lot_must_be_defrosted_before_any_portioning_and_only_warns_while_defrosting(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="FB1", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    cut = lambda cond: client.post(f"{LOTS}/{frozen['id']}/split", headers=cook, json={"temp_c": -18, "parts": [part(condition=cond, size=200, unit="g", count=5)]})
    for cond in ("chilled_raw", "frozen"):                                                 # nothing is portioned from a frozen lot until it has been defrosted
        refused = cut(cond)
        assert refused.status_code == 409 and "Defrost it first" in refused.json()["detail"]
    client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20})
    during = cut("thawed").json()                                                          # defrosting has started but is not finished: allowed with a warning
    assert during["warnings"] and "not finished" in during["warnings"][0]
    again = cut("frozen").json()                                                           # frozen again: allowed, flagged
    assert again["lots"][0]["refrozen"] is True
    assert cut("chilled_raw").status_code == 409                                           # but never kept chilled
    client.post(f"{LOTS}/{frozen['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3})
    assert cut("thawed").json()["warnings"] == []


def test_a_marinated_portion_keeps_for_the_shorter_of_its_marinated_and_normal_rule_and_is_marked(client, login, db, clock):
    from datetime import datetime
    from app import timeutil
    m, sup, cook, lot, child = setup(client, login, db)                                    # chilled rule 48 h
    delta = lambda x: round((datetime.fromisoformat(x["use_by"].replace("Z", "")) - timeutil.utc_now()).total_seconds() / 3600)
    cut = lambda **extra: client.post(f"{LOTS}/{lot['id']}/split", headers=cook, json={"temp_c": 3, "parts": [{**part(condition="chilled_raw", size=200, unit="g", count=1), **extra}]}).json()["lots"][0]
    plain, soaked = cut(), cut(marinated=True)
    assert delta(plain) == 48 and delta(soaked) == 48 and soaked["marinated"] is True and "marinated" in soaked["condition_label"]   # no marinated rule yet: the normal one applies
    assert client.put("/api/lots/rules", headers=m, json={"food_group": lot["food_group"], "condition": "marinated", "hours": 24}).status_code in (200, 201)
    assert delta(cut()) == 48 and delta(cut(marinated=True)) == 24                         # only marinated portions use the shorter rule
    labelled = client.get(f"{LOTS}/labels?ids={soaked['id']}", headers=cook)
    assert labelled.status_code == 200


def test_defrosting_records_how_it_was_done_and_other_needs_words(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="DM1", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    assert client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20, "method": "other"}).status_code == 400
    done = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20, "method": "cold_water"}).json()
    assert done["defrost_method"] == "Under cold running water"
    assert any("Under cold running water" in e["detail"] for e in client.get(f"{LOTS}/{frozen['id']}", headers=m).json()["timeline"])
    other = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="DM2", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    text = client.post(f"{LOTS}/{other['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 4, "method": "other", "method_other": "Combi oven, thaw mode"}).json()
    assert text["defrost_method"] == "Combi oven, thaw mode"


def test_large_responses_are_compressed_when_the_browser_accepts_it(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    for n in range(30):
        receive(client, sup, db, lot["food_item_id"], supplier_lot=f"GZ{n}", temp_c=3, expiry_on="2026-12-10")
    got = client.get(f"{LOTS}?kind=received&size=50", headers={**m, "Accept-Encoding": "gzip"})
    assert got.status_code == 200 and got.headers.get("content-encoding") == "gzip" and got.json()["total"] >= 30
    small = client.get(f"{LOTS}/food-items", headers={**m, "Accept-Encoding": "identity"})
    assert "content-encoding" not in small.headers


def test_a_delivery_can_be_received_on_an_earlier_time_and_only_a_manager_can_change_it_later(client, login, db, clock):
    from app import timeutil
    m, sup, cook, lot, child = setup(client, login, db)
    ago = lambda **kw: (timeutil.utc_now() - timedelta(**kw)).isoformat() + "Z"
    item = lot["food_item_id"]
    made = receive(client, sup, db, item, supplier_lot="RD1", temp_c=3, expiry_on="2026-12-30", received_at=ago(days=1)).json()
    assert abs((timeutil.utc_now() - timedelta(days=1) - __import__("datetime").datetime.fromisoformat(made["created_at"].replace("Z", ""))).total_seconds()) < 5
    assert receive(client, sup, db, item, supplier_lot="RD2", expiry_on="2026-12-30", received_at=(timeutil.utc_now() + timedelta(hours=3)).isoformat() + "Z").status_code == 400      # not the future
    assert receive(client, sup, db, item, supplier_lot="RD3", expiry_on="2026-12-30", received_at=ago(days=45)).status_code == 400                                         # not over a month back
    body = {"food_item_id": item, "condition": "chilled_raw", "supplier_id": made["supplier_id"], "supplier_lot": "RD1", "expiry_on": "2026-12-30", "temp_c": 3, "origin": "Australia", "reason": "wrong day"}
    assert client.put(f"{LOTS}/{made['id']}", headers=sup, json={**body, "received_at": ago(days=2)}).status_code == 403                                                      # a receiver cannot
    done = client.put(f"{LOTS}/{made['id']}", headers=m, json={**body, "received_at": ago(days=2)})
    assert done.status_code == 200, done.text
    assert done.json()["created_at"] < made["created_at"]
    assert any("Received date changed" in e["detail"] for e in client.get(f"{LOTS}/{made['id']}", headers=m).json()["timeline"])
    same = client.put(f"{LOTS}/{made['id']}", headers=sup, json={**body, "received_at": done.json()["created_at"]})                                                        # same time sent back: no change, so allowed
    assert same.status_code == 200


def test_the_supplier_date_caps_every_chilled_path_after_portioning(client, login, db, clock):
    from app import timeutil
    m, sup, cook, lot, child = setup(client, login, db)                                  # chilled rule 48 h, vacuum rule 24 h
    rule(client, m, condition="chilled_raw", hours=1000)                                 # a long in-house rule: only the supplier date can limit it
    chilled = receive(client, sup, db, lot["food_item_id"], condition="chilled_raw", supplier_lot="SC1", temp_c=3, qty=10, unit="kg", expiry_on="2026-03-04").json()
    end = "2026-03-04T19:59:00Z"                                                         # 23:59 local on the expiry day
    cut = lambda **extra: client.post(f"{LOTS}/{chilled['id']}/split", headers=cook, json={"temp_c": 3, "parts": [{**part(condition="chilled_raw", size=200, unit="g", count=1), **extra}]})
    first = cut().json()["lots"][0]
    assert first["use_by"] == end                                                        # the long in-house rule cannot pass the supplier's date
    later = (timeutil.utc_now() + timedelta(days=30)).isoformat() + "Z"
    for who in (cook, m):                                                                # a hand-set later date is refused for the butcher and for a manager
        assert cut(use_by=later) is not None
        assert client.post(f"{LOTS}/{chilled['id']}/split", headers=who, json={"temp_c": 3, "parts": [{**part(condition="chilled_raw", size=200, unit="g", count=1), "use_by": later}]}).status_code in (400, 403)
    fixed = client.put(f"{LOTS}/{first['id']}/portion", headers=m, json={"condition": "chilled_raw", "reason": "check"}).json()
    assert fixed["use_by"] == end                                                        # correcting the portion keeps the cap
    assert client.put(f"{LOTS}/{first['id']}/portion", headers=m, json={"condition": "chilled_raw", "reason": "later", "use_by": later}).status_code == 400
    again = client.post(f"{LOTS}/{first['id']}/split", headers=cook, json={"temp_c": 3, "parts": [part(condition="chilled_raw", size=100, unit="g", count=1)]}).json()["lots"][0]
    assert again["use_by"] <= end                                                        # a portion of a portion is capped too


def test_today_summary_counts_what_needs_attention(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    got = client.get(f"{LOTS}/today", headers=m)
    assert got.status_code == 200, got.text
    body = got.json()
    assert set(body) == {"expiring", "on_hold", "defrosting", "received_today"}
    assert body["received_today"] >= 1 and body["on_hold"] == 0
    client.post(f"{LOTS}/{lot['id']}/status", headers=m, json={"status": "on_hold", "note": "Check temperature"})
    assert client.get(f"{LOTS}/today", headers=m).json()["on_hold"] == 1


def test_use_by_preview_matches_what_the_split_will_give_and_says_what_limits_it(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    # a chilled delivery: the supplier's date (10 Dec) limits a long shelf life
    fresh = receive(client, sup, db, lot["food_item_id"], expiry_on="2026-12-10", qty=10, unit="kg").json()
    got = client.get(f"{LOTS}/{fresh['id']}/use-by-preview?condition=vacuum_chilled", headers=cook)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["problem"] is None and body["use_by"]
    made = client.post(f"{LOTS}/{fresh['id']}/split", headers=cook, json={"parts": [part(condition="vacuum_chilled", size=200, unit="g", count=1)]}).json()["lots"][0]
    assert made["use_by"] == body["use_by"]
    assert client.get(f"{LOTS}/{fresh['id']}/use-by-preview?condition=vacuum_chilled", headers=sup).status_code == 403


def test_lot_detail_carries_the_whole_family_tree_siblings_included(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    other = client.post(f"{LOTS}/{lot['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=100, unit="g", count=1, name="Trim")]}).json()["lots"][0]
    fam = client.get(f"{LOTS}/{child['id']}", headers=m).json()["family"]
    assert fam["root_id"] == lot["id"]
    assert {x["id"] for x in fam["lots"]} == {lot["id"], child["id"], other["id"]}
    assert sorted(fam["links"]) == sorted([[lot["id"], child["id"]], [lot["id"], other["id"]]])


def test_issuing_part_of_a_lot_to_another_location_makes_a_linked_lot_there_and_the_rest_stays(client, login, db, clock):
    from .helpers import loc_id
    m, sup, cook, lot, child = setup(client, login, db)
    bq = loc_id(db, "BQ")
    assert client.post(f"{LOTS}/{child['id']}/issue", headers=m, json={"location_id": child["location_id"]}).status_code == 400   # the same place
    assert client.post(f"{LOTS}/{child['id']}/issue", headers=m, json={"location_id": bq, "qty": 500}).status_code == 409        # more than is left (400 g)
    got = client.post(f"{LOTS}/{child['id']}/issue", headers=m, json={"location_id": bq, "qty": 100})
    assert got.status_code == 201, got.text
    made = got.json()
    assert made["location_id"] == bq and made["condition"] == child["condition"] and made["use_by"] == child["use_by"] and made["parent_used_up"] is False
    assert made["code"].startswith(child["code"]) and made["qty"] == 100
    rest = client.post(f"{LOTS}/{child['id']}/issue", headers=m, json={"location_id": bq})   # everything that is left
    assert rest.status_code == 201 and rest.json()["qty"] == 300 and rest.json()["parent_used_up"] is True
    assert client.get(f"{LOTS}/{child['id']}", headers=m).json()["lot"]["status"] == "used_up"
    assert client.post(f"{LOTS}/{child['id']}/issue", headers=m, json={"location_id": bq}).status_code == 409                     # used up now


def test_a_lot_still_defrosting_cannot_be_issued_until_defrosting_is_finished(client, login, db, clock):
    from .helpers import loc_id
    m, sup, cook, lot, child = setup(client, login, db)
    bq = loc_id(db, "BQ")
    assert client.post(f"{LOTS}/{child['id']}/thaw", headers=m, json={"temp_c": -18, "method": "chiller"}).status_code == 200
    blocked = client.post(f"{LOTS}/{child['id']}/issue", headers=m, json={"location_id": bq})
    assert blocked.status_code == 409 and "not finished" in blocked.json()["detail"]
    assert client.post(f"{LOTS}/{child['id']}/defrosted", headers=m, json={"fully_defrosted": True, "temp_c": 2}).status_code == 200
    done = client.post(f"{LOTS}/{child['id']}/issue", headers=m, json={"location_id": bq})
    assert done.status_code == 201 and done.json()["condition"] == "thawed" and done.json()["thawed_at"]


def test_a_butcher_can_issue_to_an_outlet_that_is_not_one_of_theirs_and_print_its_label(client, login, db, clock):
    from .helpers import loc_id
    m, sup, cook, lot, child = setup(client, login, db)
    bq = loc_id(db, "BQ")
    assert bq in {o["id"] for o in client.get(f"{LOTS}/outlets", headers=cook).json()}
    got = client.post(f"{LOTS}/{child['id']}/issue", headers=cook, json={"location_id": bq, "qty": 100})
    assert got.status_code == 201, got.text
    made = got.json()
    assert client.get(f"{LOTS}/{made['id']}", headers=cook).status_code == 403   # not one of their locations: they cannot open it
    assert client.get(f"{LOTS}/labels?ids={made['id']}&fmt=html", headers=cook).status_code == 200   # the label can always be printed by who issued it
    assert client.get(f"{LOTS}/outlets", headers=sup).status_code == 403


def test_the_label_of_a_defrosted_lot_says_keep_chilled(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    assert client.post(f"{LOTS}/{child['id']}/thaw", headers=m, json={"temp_c": -18, "method": "chiller"}).status_code == 200
    html = client.get(f"{LOTS}/labels?ids={child['id']}&fmt=html", headers=m)
    assert html.status_code == 200 and "Defrosted, keep chilled" in html.text
    frozen_html = client.get(f"{LOTS}/labels?ids={lot['id']}&fmt=html", headers=m).text
    assert "keep chilled" not in frozen_html


def test_ticked_lots_can_be_marked_used_up_or_discarded_together(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    other = client.post(f"{LOTS}/{lot['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=100, unit="g", count=1)]}).json()["lots"][0]
    assert client.post(f"{LOTS}/status-bulk", headers=cook, json={"ids": [child["id"], other["id"]], "status": "discarded"}).status_code == 400    # a reason is needed
    done = client.post(f"{LOTS}/status-bulk", headers=cook, json={"ids": [child["id"], other["id"], 999999], "status": "used_up"})
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["changed"] == 2 and body["skipped"][0]["why"] == "Lot not found"
    assert client.get(f"{LOTS}/{child['id']}", headers=m).json()["lot"]["status"] == "used_up"
    again = client.post(f"{LOTS}/status-bulk", headers=cook, json={"ids": [child["id"]], "status": "discarded", "note": "Dropped on floor"}).json()
    assert again["changed"] == 0 and "Already used up" in again["skipped"][0]["why"]


def test_a_manager_can_delete_a_received_lot_with_everything_made_from_it(client, login, db, clock):
    from sqlalchemy import func, select
    from app.models import Lot, LotEvent, LotLink
    m, sup, cook, lot, child = setup(client, login, db)
    assert client.post(f"{LOTS}/{lot['id']}/erase", headers=cook, json={"confirm_code": lot["code"], "reason": "test lot"}).status_code == 403          # managers only
    assert client.post(f"{LOTS}/{child['id']}/erase", headers=m, json={"confirm_code": child["code"], "reason": "test lot"}).status_code == 409          # a portion goes with its delivery
    assert client.post(f"{LOTS}/{lot['id']}/erase", headers=m, json={"confirm_code": "WRONG", "reason": "test lot"}).status_code == 400                # the code must be typed
    assert client.post(f"{LOTS}/{lot['id']}/erase", headers=m, json={"confirm_code": lot["code"], "reason": "x"}).status_code == 422                   # a reason is needed
    done = client.post(f"{LOTS}/{lot['id']}/erase", headers=m, json={"confirm_code": lot["code"].lower(), "reason": "Entered by mistake"})
    assert done.status_code == 200, done.text
    assert set(done.json()["deleted"]) == {lot["code"], child["code"]}
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Lot)) == 0
    assert db.scalar(select(func.count()).select_from(LotEvent)) == 0 and db.scalar(select(func.count()).select_from(LotLink)) == 0
    assert client.get(f"{LOTS}/{lot['id']}", headers=m).status_code == 404
    from app.models import AuditLog
    assert any(a.action == "lot.erase" for a in db.scalars(select(AuditLog)))   # the deletion itself stays on record


def test_using_some_packs_counts_them_down_and_closes_the_lot_at_zero(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)          # the portion lot is 2 packs of 200 g
    assert child["pack_count"] == 2 and child["packs_left"] == 2
    assert client.post(f"{LOTS}/{lot['id']}/use", headers=cook, json={"packs": 1}).status_code == 409                      # a delivery has no packs to count
    assert client.post(f"{LOTS}/{child['id']}/use", headers=cook, json={"packs": 3}).status_code == 409                    # more than are left
    one = client.post(f"{LOTS}/{child['id']}/use", headers=cook, json={"packs": 1, "note": "Lunch service"})
    assert one.status_code == 200, one.text
    assert one.json()["packs_left"] == 1 and one.json()["status"] == "active" and one.json()["pack_count"] == 2 and one.json()["qty"] == 400
    detail = client.get(f"{LOTS}/{child['id']}", headers=m).json()
    assert detail["balance"]["left"] == 200                                       # one pack of 200 g is gone from what can still be issued or defrosted
    assert any(e["kind"] == "used" and "Lunch service" in e["detail"] for e in detail["events"])
    assert client.get(f"{LOTS}/{lot['id']}", headers=m).json()["balance"]["portioned"] == 0.4   # but it still counts as portioned from the delivery
    last = client.post(f"{LOTS}/{child['id']}/use", headers=cook, json={"packs": 1}).json()
    assert last["packs_left"] == 0 and last["status"] == "used_up"
    assert client.post(f"{LOTS}/{child['id']}/use", headers=cook, json={"packs": 1}).status_code == 409                    # used up


def test_issuing_by_the_number_of_packs_keeps_the_pack_count_and_a_whole_issue_keeps_the_packs(client, login, db, clock):
    from .helpers import loc_id
    m, sup, cook, lot, _ = setup(client, login, db)
    bq = loc_id(db, "BQ")
    frozen = client.post(f"{LOTS}/{lot['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=200, unit="g", count=5)]}).json()["lots"][0]
    issue = f"{LOTS}/{frozen['id']}/issue"
    assert client.post(issue, headers=cook, json={"location_id": bq, "packs": 9}).status_code == 409   # only 5 packs there
    got = client.post(issue, headers=cook, json={"location_id": bq, "packs": 2})
    assert got.status_code == 201, got.text
    out = got.json()
    assert out["pack_count"] == 2 and out["qty"] == 400 and out["condition"] == "frozen" and out["pack_description"] == "200 g"
    assert client.get(f"{LOTS}/labels", params={"ids": out["id"], "style": "pack", "fmt": "html"}, headers=cook).status_code == 200
    rest = client.post(issue, headers=cook, json={"location_id": bq}).json()   # everything that is left goes: 3 packs of 200 g
    assert rest["pack_count"] == 3 and rest["parent_used_up"] is True


def test_a_weight_can_be_cut_into_packs_when_issuing_and_a_plain_weight_stays_one_container(client, login, db, clock):
    from .helpers import loc_id
    m, sup, cook, lot, _ = setup(client, login, db)
    bq = loc_id(db, "BQ")
    tub = client.post(f"{LOTS}/{lot['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=1000, unit="g", count=1)]}).json()["lots"][0]
    issue = f"{LOTS}/{tub['id']}/issue"
    assert client.post(issue, headers=cook, json={"location_id": bq, "packs": 2}).status_code == 409   # a container with no packs needs a weight
    cut = client.post(issue, headers=cook, json={"location_id": bq, "qty": 600, "packs": 3}).json()
    assert cut["pack_count"] == 3 and cut["qty"] == 600 and cut["pack_description"] == "200 g"
    plain = client.post(issue, headers=cook, json={"location_id": bq, "qty": 100}).json()
    assert plain["pack_count"] == 1

def frozen_packs(client, cook, lot, count, size=200):
    return client.post(f"{LOTS}/{lot['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=size, unit="g", count=count)]}).json()["lots"][0]


def test_defrosting_by_the_number_of_packs_keeps_the_pack_count_and_leaves_the_rest_frozen(client, login, db, clock):
    m, sup, cook, lot, _ = setup(client, login, db)
    frozen = frozen_packs(client, cook, lot, 5)
    thaw = f"{LOTS}/{frozen['id']}/thaw"
    assert client.post(thaw, headers=cook, json={"temp_c": -20, "packs": 9}).status_code == 409  # only 5 packs there
    got = client.post(thaw, headers=cook, json={"temp_c": -20, "packs": 2})
    assert got.status_code == 200, got.text
    out = got.json()
    assert out["partial"] and out["packs"] == 2 and out["pack_count"] == 2 and out["qty"] == 400 and out["condition"] == "thawed"
    left = client.get(f"{LOTS}/{frozen['id']}", headers=cook).json()["balance"]["left"]
    assert left == 600  # three packs are still frozen under the original label
    labels = client.get(f"{LOTS}/labels", params={"ids": out["id"], "style": "pack"}, headers=cook)
    assert labels.status_code == 200
    rest = client.post(thaw, headers=cook, json={"temp_c": -20, "packs": 3})  # the three left, which is all of it
    assert rest.status_code == 200 and rest.json()["partial"] is False and rest.json()["packs"] == 5


def test_a_weight_can_be_split_into_packs_when_defrosting_and_a_whole_container_can_be_cut_into_packs(client, login, db, clock):
    m, sup, cook, lot, _ = setup(client, login, db)
    tub = frozen_packs(client, cook, lot, 1, size=1000)
    got = client.post(f"{LOTS}/{tub['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 600, "packs": 3}).json()
    assert got["partial"] and got["pack_count"] == 3 and got["qty"] == 600 and got["pack_description"].startswith("200")
    whole = frozen_packs(client, cook, lot, 1, size=1000)
    all_of_it = client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 1000, "packs": 4}).json()
    assert all_of_it["partial"] is False and all_of_it["pack_count"] == 4 and all_of_it["id"] == whole["id"]
    plain = frozen_packs(client, cook, lot, 1, size=500)  # a container with no packs: by packs alone is refused
    assert client.post(f"{LOTS}/{plain['id']}/thaw", headers=cook, json={"temp_c": -20, "packs": 2}).status_code == 409


def test_a_manager_undoes_a_whole_defrost_while_the_lot_is_unused(client, login, db, clock):
    from sqlalchemy import select
    from app.models import AuditLog, LotEvent, TemperatureReading
    from .test_two_step_logs import make
    m, sup, cook, lot, child = setup(client, login, db)
    make(client, m, db, "defrosting")
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="UD1", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-10").json()
    thawed = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20}).json()
    assert thawed["condition"] == "thawed" and thawed["use_by"] != frozen["use_by"]
    clock.advance(hours=1)
    assert client.post(f"{LOTS}/{frozen['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3}).json()["monitoring"]["recorded"] is True
    assert client.post(f"{LOTS}/{frozen['id']}/undo-defrost", headers=sup, json={"reason": "Wrong lot"}).status_code == 403    # receiving is not enough
    assert client.post(f"{LOTS}/{frozen['id']}/undo-defrost", headers=m, json={"reason": "x"}).status_code == 422
    back = client.post(f"{LOTS}/{frozen['id']}/undo-defrost", headers=m, json={"reason": "Wrong lot"})
    assert back.status_code == 200, back.text
    assert back.json()["condition"] == "frozen" and back.json()["use_by"] == frozen["use_by"] and back.json()["thawed_at"] is None and back.json()["restored"] == "frozen"
    kinds = [e.kind for e in db.scalars(select(LotEvent).where(LotEvent.lot_id == frozen["id"]))]
    assert "thaw" not in kinds and "defrosted" not in kinds and "undo" in kinds
    assert [r.rejected_at is not None for r in db.scalars(select(TemperatureReading).where(TemperatureReading.recorded_by.is_not(None)).order_by(TemperatureReading.id))].count(True) == 2  # time in and time out
    assert db.scalars(select(AuditLog).where(AuditLog.action == "lot.undo_defrost")).first() is not None
    assert client.post(f"{LOTS}/{frozen['id']}/undo-defrost", headers=m, json={"reason": "Again"}).status_code == 409   # it is frozen now
    again = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20})
    assert again.status_code == 200 and again.json()["condition"] == "thawed"                                            # and can be defrosted properly


def test_undoing_a_part_defrost_cancels_the_part_and_gives_the_quantity_back(client, login, db, clock):
    from app.services.traceability import balance
    from app.models import Lot
    m, sup, cook, lot, child = setup(client, login, db)
    big = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="UD2", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    part_ = client.post(f"{LOTS}/{big['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 5}).json()
    assert balance(db, db.get(Lot, big["id"]))["left"] == 7
    done = client.post(f"{LOTS}/{part_['id']}/undo-defrost", headers=m, json={"reason": "Defrosted the wrong lot"})
    assert done.status_code == 200, done.text
    assert done.json()["code"] == big["code"] and done.json()["undone"] == part_["code"] and done.json()["restored"] == "quantity"
    db.expire_all()
    assert db.get(Lot, part_["id"]) is None and balance(db, db.get(Lot, big["id"]))["left"] == 12
    assert client.get(f"{LOTS}/{part_['id']}", headers=m).status_code == 404


def test_a_defrost_cannot_be_undone_once_the_lot_was_used(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="UD3", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-10").json()
    client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20})
    split = client.post(f"{LOTS}/{whole['id']}/split", headers=cook, json={"parts": [part(condition="thawed", size=200, unit="g", count=2)]})
    assert split.status_code == 201, split.text
    blocked = client.post(f"{LOTS}/{whole['id']}/undo-defrost", headers=m, json={"reason": "Wrong lot"})
    assert blocked.status_code == 409 and "already portioned or issued" in blocked.json()["detail"]
    assert client.post(f"{LOTS}/{lot['id']}/undo-defrost", headers=m, json={"reason": "Not defrosted"}).status_code == 409


def test_a_butcher_or_manager_freezes_a_defrosted_lot_again_and_the_label_says_possibly_refrozen(client, login, db, clock):
    from sqlalchemy import select
    from app.models import AuditLog, LotEvent
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="RZ1", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-30").json()
    assert client.post(f"{LOTS}/{whole['id']}/refreeze", headers=cook, json={"reason": "Not defrosted yet"}).status_code == 409      # only a defrosted lot
    thawed = client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20}).json()
    assert client.post(f"{LOTS}/{whole['id']}/refreeze", headers=sup, json={"reason": "Plans changed"}).status_code == 403          # receiving is not enough
    assert client.post(f"{LOTS}/{whole['id']}/refreeze", headers=cook, json={"reason": "x"}).status_code == 422
    clock.advance(hours=2)
    done = client.post(f"{LOTS}/{whole['id']}/refreeze", headers=cook, json={"reason": "Plans changed, not needed today"})   # the butcher
    assert done.status_code == 200, done.text
    got = done.json()
    assert got["condition"] == "frozen" and got["refrozen"] is True and got["code"] == whole["code"]
    assert got["use_by"] > thawed["use_by"]                                                      # frozen again: the in-house frozen shelf life counts from now, not the short defrosted one
    page = client.get(f"{LOTS}/{whole['id']}", headers=m).json()
    assert any(e["kind"] == "refreeze" and "Plans changed" in e["detail"] for e in page["events"]) and page["refreeze_blocked"] == "Not defrosted"
    assert db.scalars(select(AuditLog).where(AuditLog.action == "lot.refreeze")).first() is not None
    label = client.get(f"{LOTS}/labels?ids={whole['id']}&fmt=html", headers=m).text
    assert "possibly refrozen" in label and "Frozen again" in label                              # the printed label says it
    plain = client.get(f"{LOTS}/labels?ids={child['id']}&fmt=html", headers=m).text
    assert "possibly refrozen" not in plain                                                      # an ordinary lot's label is unchanged


def test_a_lot_past_its_defrosted_use_by_can_still_be_frozen_again_and_it_is_flagged(client, login, db, clock):
    from sqlalchemy import select
    from app.models import AuditLog
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="RZ2", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-30").json()
    client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20})
    clock.advance(days=3)                                                                        # past the 24 hour defrosted shelf life
    done = client.post(f"{LOTS}/{whole['id']}/refreeze", headers=cook, json={"reason": "Forgot it"})
    assert done.status_code == 200 and done.json()["condition"] == "frozen" and done.json()["refrozen"] is True and done.json()["past_use_by"] is False     # a new frozen use-by
    page = client.get(f"{LOTS}/{whole['id']}", headers=m).json()
    assert any(e["kind"] == "refreeze" and "after the defrosted use-by" in e["detail"] for e in page["events"])
    assert any(a.action == "lot.refreeze" and a.after.get("after_defrosted_use_by") for a in db.scalars(select(AuditLog)))
    assert "REFROZEN" in client.get(f"{LOTS}/labels?ids={whole['id']}&fmt=html", headers=m).text
    other = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="RZ9", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-30").json()
    client.post(f"{LOTS}/{other['id']}/thaw", headers=cook, json={"temp_c": -20})
    client.post(f"{LOTS}/{other['id']}/status", headers=m, json={"status": "on_hold", "note": "Held for a check"})
    assert client.post(f"{LOTS}/{other['id']}/refreeze", headers=cook, json={"reason": "Held lot"}).status_code == 409     # only the use-by is overridden, never a hold


def test_defrost_and_portion_in_one_save_for_a_butcher_with_the_refrozen_flag(client, login, db, clock):
    from sqlalchemy import select
    from app.models import AuditLog, Lot
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="DP1", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    url = f"{LOTS}/{frozen['id']}/defrost-and-portion"
    assert client.put("/api/settings", json={"values": {"defrost.max_hours": 0}}, headers=m).status_code == 200      # this one is about the refrozen flag, not the longest defrost
    clock.advance(days=5)
    started = (timeutil.utc_now() - timedelta(days=4)).isoformat() + "Z"
    ended = (timeutil.utc_now() - timedelta(days=3)).isoformat() + "Z"                                        # finished 3 days ago: the 24 hour defrosted shelf life counted from here has passed too
    thaw = {"temp_c": -20, "qty": 4, "started_at": started, "finished_at": ended, "core_temp_c": 3, "back_dated_reason": "forgot"}
    split = {"parts": [part(condition="frozen", size=200, unit="g", count=20)]}
    assert client.post(url, headers=sup, json={"thaw": thaw, "split": split}).status_code == 403                           # receiving alone is not enough
    assert client.post(url, headers=cook, json={"thaw": {k: v for k, v in thaw.items() if k != "finished_at"}, "split": split}).status_code == 422      # the time out is needed
    kept = client.post(url, headers=cook, json={"thaw": thaw, "split": {"parts": [part(condition="thawed", size=200, unit="g", count=20)]}})
    assert kept.status_code == 409 and "frozen again" in kept.json()["detail"]                                            # past its defrosted use-by: only to be frozen again
    assert db.scalar(select(Lot).where(Lot.id == frozen["id"])).condition == "frozen"                                      # nothing was saved: the defrost was rolled back too
    done = client.post(url, headers=cook, json={"thaw": thaw, "split": split})
    assert done.status_code == 201, done.text
    got = done.json()
    assert got["defrosted"]["condition"] == "thawed" and len(got["lots"]) == 1 and got["lots"][0]["condition"] == "frozen" and got["lots"][0]["refrozen"] is True
    assert got["lots"][0]["past_use_by"] is False and any("had passed" in w for w in got["warnings"])
    page = client.get(f"{LOTS}/{got['lots'][0]['id']}", headers=m).json()
    assert any("after the defrosted use-by" in e["detail"] for e in page["timeline"])
    assert any(a.action == "lot.split" and a.after and a.after.get("refrozen_after_defrosted_use_by") for a in db.scalars(select(AuditLog)))
    assert "REFROZEN" in client.get(f"{LOTS}/labels?ids={got['lots'][0]['id']}&fmt=html", headers=m).text


def test_freezing_again_keeps_the_same_quantity_and_packs(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="RZ3", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-30").json()
    thawed = client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 4, "packs": 5}).json()    # defrosted whole and cut into 5 packs
    assert thawed["pack_count"] == 5 and thawed["qty"] == 4
    got = client.post(f"{LOTS}/{whole['id']}/refreeze", headers=cook, json={"reason": "Not needed today"}).json()
    assert (got["id"], got["qty"], got["unit"], got["pack_count"], got["pack_description"]) == (thawed["id"], thawed["qty"], thawed["unit"], thawed["pack_count"], thawed["pack_description"])
    before = client.get(f"{LOTS}/{whole['id']}", headers=m).json()
    assert before["forward"] == [] and before["back"] == []                                   # still the one lot: nothing was created or cut


def test_a_lot_frozen_again_can_be_defrosted_again_counting_from_the_new_start(client, login, db, clock):
    from sqlalchemy import select
    from app.models import LotEvent
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="RZ4", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-30").json()
    first = client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20}).json()
    assert client.post(f"{LOTS}/{whole['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3}).status_code == 200
    clock.advance(hours=2)
    assert client.post(f"{LOTS}/{whole['id']}/refreeze", headers=cook, json={"reason": "Not needed"}).status_code == 200
    clock.advance(hours=5)
    second = client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20})
    assert second.status_code == 200, second.text
    got = second.json()
    assert got["condition"] == "thawed" and got["use_by"] > first["use_by"]                       # counted freely from the new start
    page = client.get(f"{LOTS}/{whole['id']}", headers=m).json()
    assert page["defrost"]["count"] == 2 and page["lot"]["refrozen"] is True
    assert page["defrost"]["finished_at"] is None                                                  # the first round's time out does not finish the second
    # the second round is not finished yet, so the earlier time out does not count
    assert client.post(f"{LOTS}/{whole['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3}).status_code == 200
    assert client.post(f"{LOTS}/{whole['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3}).status_code == 409
    assert client.get(f"{LOTS}/{whole['id']}", headers=m).json()["defrost"]["finished_at"] is not None
    label = client.get(f"{LOTS}/labels?ids={whole['id']}&fmt=html", headers=m).text
    assert "defrosted 2 times" in label and "possibly refrozen" in label
    card = client.get(f"{LOTS}/card/{whole['code']}", headers=sup).json()                          # the QR card says it too
    assert card["defrost_count"] == 2 and card["refrozen"] is True
    assert db.query(LotEvent).filter(LotEvent.lot_id == whole["id"], LotEvent.kind == "thaw").count() == 2
    assert client.post(f"{LOTS}/{whole['id']}/refreeze", headers=cook, json={"reason": "Again"}).status_code == 200   # and frozen a second time


def test_undoing_the_second_defrost_puts_the_first_round_back(client, login, db, clock):
    from app.models import LotEvent
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="RZ5", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-30").json()
    client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20})
    client.post(f"{LOTS}/{whole['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3})
    clock.advance(hours=2)
    refrozen = client.post(f"{LOTS}/{whole['id']}/refreeze", headers=cook, json={"reason": "Not needed"}).json()
    clock.advance(hours=1)
    client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20})
    undone = client.post(f"{LOTS}/{whole['id']}/undo-defrost", headers=m, json={"reason": "Wrong lot"})
    assert undone.status_code == 200, undone.text
    assert undone.json()["condition"] == "frozen" and undone.json()["use_by"] == refrozen["use_by"]
    kinds = [e.kind for e in db.query(LotEvent).filter(LotEvent.lot_id == whole["id"]).order_by(LotEvent.id)]
    assert kinds.count("thaw") == 1 and kinds.count("defrosted") == 1 and "refreeze" in kinds   # the first round is still on record
    assert client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20}).status_code == 200            # and it can be defrosted again


def test_a_portion_cut_from_a_defrosted_lot_and_kept_defrosted_can_be_frozen_again(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="RZ6", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-30").json()
    client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20})
    made = client.post(f"{LOTS}/{whole['id']}/split", headers=cook, json={"parts": [part(condition="thawed", size=200, unit="g", count=2)]}).json()["lots"][0]
    assert made["condition"] == "thawed" and made["thawed_at"] is None                            # no defrost of its own on record
    assert client.get(f"{LOTS}/{made['id']}", headers=m).json()["refreeze_blocked"] is None       # so the page offers Freeze again
    clock.advance(hours=1)
    done = client.post(f"{LOTS}/{made['id']}/refreeze", headers=cook, json={"reason": "Not needed today"})
    assert done.status_code == 200, done.text
    got = done.json()
    assert got["condition"] == "frozen" and got["refrozen"] is True and (got["qty"], got["pack_count"]) == (made["qty"], made["pack_count"])
    assert "possibly refrozen" in client.get(f"{LOTS}/labels?ids={made['id']}&fmt=html", headers=m).text


def test_a_manager_undoes_a_cut_and_the_quantity_goes_back_to_the_lot(client, login, db, clock):
    from app.models import Lot
    from app.services.traceability import balance
    m, sup, cook, lot, child = setup(client, login, db)
    left = balance(db, db.get(Lot, lot["id"]))["left"]
    assert client.post(f"{LOTS}/{child['id']}/undo-cut", headers=sup, json={"reason": "Wrong lot"}).status_code == 403      # receiving is not enough
    assert client.post(f"{LOTS}/{child['id']}/undo-cut", headers=m, json={"reason": "x"}).status_code == 422
    assert client.get(f"{LOTS}/{child['id']}", headers=m).json()["undo_cut_blocked"] is None
    done = client.post(f"{LOTS}/{child['id']}/undo-cut", headers=m, json={"reason": "Cut from the wrong lot"})
    assert done.status_code == 200, done.text
    assert done.json()["code"] == lot["code"] and done.json()["undone"] == child["code"] and done.json()["restored_to"] == lot["code"]
    db.expire_all()
    assert db.get(Lot, child["id"]) is None and balance(db, db.get(Lot, lot["id"]))["left"] == left + 0.4   # the two 200 g packs are back
    assert client.get(f"{LOTS}/{child['id']}", headers=m).status_code == 404
    page = client.get(f"{LOTS}/{lot['id']}", headers=m).json()
    assert any(e["kind"] == "undo" and "Cut from the wrong lot" in e["detail"] for e in page["events"])


def test_a_cut_cannot_be_undone_once_the_portion_was_used_or_for_a_defrosted_part(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    assert client.post(f"{LOTS}/{child['id']}/use", headers=cook, json={"packs": 1}).status_code == 200
    blocked = client.post(f"{LOTS}/{child['id']}/undo-cut", headers=m, json={"reason": "Wrong lot"})
    assert blocked.status_code == 409 and "already used" in blocked.json()["detail"]
    assert client.post(f"{LOTS}/{lot['id']}/undo-cut", headers=m, json={"reason": "Not a portion"}).status_code == 409   # a delivery has no cut
    big = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="UC1", temp_c=-19, qty=12, unit="kg", expiry_on="2026-12-10").json()
    part_ = client.post(f"{LOTS}/{big['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 5}).json()
    again = client.post(f"{LOTS}/{part_['id']}/undo-cut", headers=m, json={"reason": "Wrong"})
    assert again.status_code == 409 and "Undo defrost" in again.json()["detail"]


def test_undoing_a_cut_reopens_a_lot_that_the_cut_used_up(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], supplier_lot="UC2", qty=4, unit="kg", expiry_on="2026-12-30").json()
    made = client.post(f"{LOTS}/{whole['id']}/split", headers=cook, json={"parts": [part(condition="chilled_raw", size=2, unit="kg", count=2)], "finish_parent": True})
    assert made.status_code == 201, made.text
    assert client.get(f"{LOTS}/{whole['id']}", headers=m).json()["lot"]["status"] == "used_up"
    cut = made.json()["lots"][0]
    done = client.post(f"{LOTS}/{cut['id']}/undo-cut", headers=m, json={"reason": "Wrong lot"})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "active"


def test_a_butcher_can_undo_a_defrost_and_a_cut(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    whole = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="BU1", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-30").json()
    client.post(f"{LOTS}/{whole['id']}/thaw", headers=cook, json={"temp_c": -20})
    back = client.post(f"{LOTS}/{whole['id']}/undo-defrost", headers=cook, json={"reason": "Wrong lot, butcher"})        # the butcher
    assert back.status_code == 200 and back.json()["condition"] == "frozen"
    cut = client.post(f"{LOTS}/{child['id']}/undo-cut", headers=cook, json={"reason": "Wrong lot, butcher"})
    assert cut.status_code == 200 and cut.json()["undone"] == child["code"]


def test_a_butcher_can_correct_a_portion(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    assert fix(client, sup, child).status_code == 403                                           # receiving is not enough
    done = fix(client, cook, child)                                                             # the butcher
    assert done.status_code == 200, done.text
    assert done.json()["condition"] == "vacuum_chilled"


def test_a_manager_can_lock_received_deliveries_for_butchers(client, login, db, clock):
    from .test_traceability import hire, make_role
    m, sup, cook, lot, child = setup(client, login, db)
    made = make_role(client, m, label="Butcher and receiver", tier="steward", permissions=["dashboard.view", "lot.view", "lot.receive", "lot.split", "temp.record"])
    assert made.status_code in (200, 201), made.text
    both = hire(client, db, m, made.json()["name"], "both@example.com")
    item = lot["food_item_id"]
    fix_body = {"food_item_id": item, "condition": "chilled_raw", "supplier_id": lot["supplier_id"], "supplier_lot": lot["supplier_lot"], "produced_on": None, "expiry_on": "2026-12-10",
                "temp_c": 2.5, "qty": 11, "unit": "kg", "origin": "Brazil", "reason": "Wrong weight"}
    fresh = receive(client, sup, db, item, supplier_lot="LK1", expiry_on="2026-12-10", qty=10, unit="kg").json()
    body = {**fix_body, "supplier_lot": "LK1"}
    assert client.get(f"{LOTS}/{fresh['id']}", headers=both).json()["delivery_locked"] is False
    assert client.put("/api/settings", json={"values": {"lots.lock_delivery_for_butchers": 1}}, headers=m).status_code == 200
    page = client.get(f"{LOTS}/{fresh['id']}", headers=both).json()
    assert page["delivery_locked"] is True
    locked = client.put(f"{LOTS}/{fresh['id']}", headers=both, json=body)
    assert locked.status_code == 403 and "locked" in locked.json()["detail"]                         # a person who both receives and portions is locked
    assert client.get(f"{LOTS}/{fresh['id']}", headers=sup).json()["delivery_locked"] is False       # a receiver who does not portion is not
    assert client.put(f"{LOTS}/{fresh['id']}", headers=sup, json=body).status_code == 200
    assert client.put(f"{LOTS}/{fresh['id']}", headers=m, json={**body, "reason": "Manager fix"}).status_code == 200
    client.put("/api/settings", json={"values": {"lots.lock_delivery_for_butchers": 0}}, headers=m)
    assert client.put(f"{LOTS}/{fresh['id']}", headers=both, json={**body, "reason": "Unlocked again"}).status_code == 200


def test_a_back_dated_defrost_past_its_use_by_is_saved_only_as_a_record_with_a_reason(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="BD1", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    clock.advance(hours=24 * 6)                                                                           # it sat in the freezer; the defrost it forgot to record started 4 days ago
    long_ago = (timeutil.utc_now() - timedelta(days=4)).isoformat() + "Z"
    body = {"temp_c": -20, "qty": 4, "started_at": long_ago}
    refused = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json=body)
    assert refused.status_code == 400 and "back-dated entry" in refused.json()["detail"] and "use-by was" in refused.json()["detail"]
    assert client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={**body, "back_dated_reason": "typed text"}).status_code == 422
    assert client.post(f"{LOTS}/{frozen['id']}/thaw", headers=sup, json={**body, "back_dated_reason": "forgot"}).status_code == 403      # receiving alone is not enough
    done = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={**body, "back_dated_reason": "forgot"})
    assert done.status_code == 200, done.text
    got = done.json()
    assert got["condition"] == "thawed" and got["past_use_by"] is True
    assert client.post(f"{LOTS}/{got['id']}/split", headers=cook, json={"parts": [part(condition="thawed")]}).status_code == 409   # a record only: past its use-by
    timeline = client.get(f"{LOTS}/{got['id']}", headers=m).json()["timeline"]
    assert any("Back-dated record" in e["detail"] and "Forgot to record it on the day" in e["detail"] for e in timeline)


def test_a_defrost_with_no_time_out_stops_at_the_longest_defrost_and_only_a_manager_can_record_a_later_time_out(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    assert client.get("/api/settings", headers=m).json()["settings"]["defrost.max_hours"] == 72
    assert client.put("/api/settings", json={"values": {"defrost.max_hours": 10}}, headers=m).status_code == 200
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="MX1", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    thawed = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20}).json()
    started = timeutil.utc_now()
    assert datetime.fromisoformat(thawed["use_by"].replace("Z", "")).replace(tzinfo=None) <= started + timedelta(hours=10, minutes=1)   # the 24 h rule is cut to the 10 h limit
    clock.advance(hours=11)
    assert client.post(f"{LOTS}/{thawed['id']}/split", headers=cook, json={"parts": [part(condition="frozen", size=200, unit="g", count=1)]}).status_code == 409
    blocked = client.post(f"{LOTS}/{thawed['id']}/refreeze", headers=cook, json={"reason": "not needed today"})
    assert blocked.status_code == 409 and "manager must record the time out" in blocked.json()["detail"]
    refused = client.post(f"{LOTS}/{thawed['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3})
    assert refused.status_code == 409 and "only a manager" in refused.json()["detail"]
    done = client.post(f"{LOTS}/{thawed['id']}/defrosted", headers=m, json={"fully_defrosted": True, "temp_c": 3})
    assert done.status_code == 200 and any("more than 10 hours" in w for w in done.json()["warnings"])
    assert not any("counted from now" in e["detail"] for e in client.get(f"{LOTS}/{thawed['id']}", headers=m).json()["events"])      # a late time out gives no fresh shelf life
    # a time out entered together with the time in is also held to the limit for a butcher
    other = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="MX2", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    clock.advance(hours=13)
    started_at = (timeutil.utc_now() - timedelta(hours=12)).isoformat() + "Z"
    body = {"temp_c": -20, "started_at": started_at, "finished_at": timeutil.utc_now().isoformat() + "Z", "core_temp_c": 3}
    assert client.post(f"{LOTS}/{other['id']}/thaw", headers=cook, json=body).status_code == 409
    assert client.put("/api/settings", json={"values": {"defrost.max_hours": 0}}, headers=m).status_code == 200
    assert client.post(f"{LOTS}/{other['id']}/thaw", headers=cook, json=body).status_code == 200      # 0 = no limit


def test_the_defrosted_shelf_life_starts_when_defrosting_is_finished(client, login, db, clock):
    from sqlalchemy import select
    from app.models import AuditLog
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="SL1", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    started = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20}).json()
    first = started["use_by"]                                                                       # while it defrosts: counted from the time in, so it never runs unlimited
    clock.advance(hours=20)
    done = client.post(f"{LOTS}/{frozen['id']}/defrosted", headers=cook, json={"fully_defrosted": True, "temp_c": 3})
    assert done.status_code == 200
    after = client.get(f"{LOTS}/{frozen['id']}", headers=m).json()
    assert after["lot"]["use_by"] > first                                                             # now counted from the time out: 24 h from the finish, not from the start
    assert any(e["kind"] == "defrosted" and "counted from now" in e["detail"] for e in after["events"])
    assert any(a.action == "lot.defrosted" and a.after.get("use_by") for a in db.scalars(select(AuditLog)))
    both = client.post(f"{LOTS}/{frozen['id']}/refreeze", headers=cook, json={"reason": "Not needed"})
    assert both.status_code == 200


def test_the_lot_list_says_what_a_lot_was_cut_from_and_what_is_left_of_a_lot_with_portions(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    items = client.get(f"{LOTS}?size=50", headers=m).json()["items"]
    by_id = {x["id"]: x for x in items}
    assert by_id[child["id"]]["from_codes"] == [lot["code"]]                       # the portions say which lot they were cut from
    assert by_id[lot["id"]]["from_codes"] == []
    balance = by_id[lot["id"]]["balance"]                                           # and the lot they came from says how much is in them and how much is left
    assert balance["portioned"] > 0 and balance["left"] == round(balance["qty"] - balance["portioned"] - balance["waste"], 2)
    assert by_id[child["id"]]["balance"] is None


def test_defrost_portion_and_log_dates_cannot_come_before_the_meat_was_received_or_produced(client, login, db, clock):
    from app import timeutil
    from app.models import ReadingLot
    m, sup, cook, lot, child = setup(client, login, db)
    item = lot["food_item_id"]
    ago = lambda **kw: (timeutil.utc_now() - timedelta(**kw)).isoformat() + "Z"
    today = timeutil.utc_now().date()
    # produced after the day it was received: refused when received, and when the received day is moved
    late = receive(client, sup, db, item, supplier_lot="PD1", expiry_on="2026-12-30", produced_on=(today + timedelta(days=2)).isoformat())
    assert late.status_code == 400 and "cannot be after the day it was received" in late.json()["detail"]
    assert receive(client, sup, db, item, supplier_lot="PD2", expiry_on="2026-12-30", produced_on=(today - timedelta(days=1)).isoformat(), received_at=ago(days=3)).status_code == 400
    # a defrost cannot start before it was received
    other = receive(client, sup, db, item, supplier_lot="PD4", condition="frozen", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    assert client.post(f"{LOTS}/{other['id']}/thaw", headers=cook, json={"temp_c": -20, "started_at": ago(days=2)}).status_code == 400
    # a time out cannot be before the time in
    third = receive(client, sup, db, item, supplier_lot="PD5", condition="frozen", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    clock.advance(hours=4)
    backwards = client.post(f"{LOTS}/{third['id']}/thaw", headers=cook, json={"temp_c": -20, "started_at": ago(hours=1), "finished_at": ago(hours=3), "core_temp_c": 3})
    assert backwards.status_code == 400 and "time out" in backwards.json()["detail"]
    # a Defrosting log check on a lot cannot be dated before the lot was received
    from .test_two_step_logs import checks, make
    point = make(client, m, db, "defrosting")
    start = checks(point, "start")[0]
    before = ago(days=1)
    refused = client.post("/api/monitoring/readings", headers=m, json={"equipment_id": point["id"], "schedule_id": start["id"], "value": -20, "lot_ids": [other["id"]], "recorded_at": before})
    assert refused.status_code == 400 and "was received" in refused.json()["detail"]


def test_the_defrosting_log_picks_lots_refuses_a_second_time_in_and_asks_why_when_there_is_no_lot(client, login, db, clock):
    from .test_two_step_logs import checks, make
    m, sup, cook, lot, child = setup(client, login, db)
    item = lot["food_item_id"]
    point = make(client, m, db, "defrosting")
    a = receive(client, sup, db, item, supplier_lot="DL-A", condition="frozen", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    b = receive(client, sup, db, item, supplier_lot="DL-B", condition="frozen", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    listed = client.get(f"{LOTS}/defrostable", headers=cook).json()
    assert {x["code"] for x in listed["frozen"]} >= {a["code"], b["code"]} and listed["defrosting"] == []
    assert [x["code"] for x in client.get(f"{LOTS}/defrostable", headers=cook, params={"q": "DL-A"}).json()["frozen"]] == [a["code"]]
    time_in = lambda **extra: client.post("/api/monitoring/readings/batch", headers=m, json={"equipment_id": point["id"], "readings": [{"schedule_id": c["id"], "value": -20, **extra} for c in checks(point, "start")]})
    assert time_in(lot_ids=[a["id"]]).status_code == 201
    again = time_in(lot_ids=[a["id"]])                                                       # the same lot cannot go into defrosting twice
    assert again.status_code == 409 and "already defrosting" in again.json()["detail"]
    going = client.get(f"{LOTS}/defrostable", headers=cook).json()
    assert [x["code"] for x in going["defrosting"]] == [a["code"]] and a["code"] not in {x["code"] for x in going["frozen"]}
    # a food typed by name needs a reason, a lot does not
    assert time_in(reference="Prawns, shop-bought").status_code == 400
    named = time_in(reference="Prawns, shop-bought", comment="Bought in a shop, not a lot")
    assert named.status_code == 201
    # a manager can link that entry to the lot it really was
    waiting = client.get(f"{LOTS}/unlinked-defrosts", headers=m).json()
    assert [x["reference"] for x in waiting] == ["Prawns, shop-bought"]
    assert client.get(f"{LOTS}/unlinked-defrosts", headers=cook).status_code == 403
    assert client.post(f"{LOTS}/unlinked-defrosts/{waiting[0]['reading_id']}/link", headers=cook, json={"lot_id": b["id"]}).status_code == 403
    assert client.post(f"{LOTS}/unlinked-defrosts/{waiting[0]['reading_id']}/link", headers=m, json={"lot_id": b["id"]}).json()["lot"] == b["code"]
    assert client.get(f"{LOTS}/unlinked-defrosts", headers=m).json() == []
    assert client.post(f"{LOTS}/unlinked-defrosts/{waiting[0]['reading_id']}/link", headers=m, json={"lot_id": b["id"]}).status_code == 404   # already linked


def test_recent_activity_on_a_lot_shows_a_defrost_and_a_cut_made_moments_ago(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="RA1", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    assert client.get(f"{LOTS}/{frozen['id']}/recent", headers=cook).json() == []
    part = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 5}).json()
    seen = client.get(f"{LOTS}/{frozen['id']}/recent", headers=cook).json()
    assert [x["kind"] for x in seen] == ["cut"] and seen[0]["code"] == part["code"]
    clock.advance(minutes=30)
    assert client.get(f"{LOTS}/{frozen['id']}/recent", headers=cook).json() == []             # only the last 15 minutes
    assert len(client.get(f"{LOTS}/{frozen['id']}/recent", headers=cook, params={"minutes": 120}).json()) == 1


def test_defrosting_now_shows_the_limit_and_the_defrosted_list_shows_the_portions_cut(client, login, db, clock):
    m, sup, cook, lot, child = setup(client, login, db)
    client.put("/api/settings", headers=m, json={"settings": {"defrost.max_hours": 72}})
    frozen = receive(client, sup, db, lot["food_item_id"], condition="frozen", supplier_lot="DN1", temp_c=-19, qty=10, unit="kg", expiry_on="2026-12-30").json()
    part = client.post(f"{LOTS}/{frozen['id']}/thaw", headers=cook, json={"temp_c": -20, "qty": 4}).json()
    now = client.get(f"{LOTS}/defrosting", headers=cook).json()["items"][0]
    assert now["max_hours"] == 72 and now["over_limit"] is False
    clock.advance(hours=80)
    assert client.get(f"{LOTS}/defrosting", headers=cook).json()["items"][0]["over_limit"] is True
    listed = client.get(f"{LOTS}/defrosted", headers=m).json()["items"]
    assert next(x for x in listed if x["code"] == part["code"])["over_limit"] is True
    assert next(x for x in listed if x["code"] == part["code"])["portions"] == []
