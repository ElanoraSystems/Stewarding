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
    assert fix(client, cook, child).status_code == 403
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
    assert client.post(f"{LOTS}/{child['id']}/split", headers=cook, json={"parts": [part(condition="frozen")]}).status_code == 201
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
    import subprocess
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
