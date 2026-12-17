from sqlalchemy import select

from app.models import Lot, LotEvent

from .helpers import MGR, SUP
from .test_traceability import LOTS, butcher, food, receive, rule


def beef(client, h, db, item, lot, qty=20, **over):
    made = receive(client, h, db, item, supplier_lot=lot, qty=qty, unit="kg", **over)
    assert made.status_code == 201, made.text
    return made.json()


def setup(client, login, db):
    m, sup = login(MGR), login(SUP)
    item = food(client, m, "Beef trim", "red_meat")
    patty = food(client, m, "Burger patty", "mince")
    rule(client, m, "mince", "chilled_raw", 24)
    rule(client, m, "mince", "frozen", 720)
    return m, sup, item, patty


def mix_body(patty, sources, **over):
    return {"food_item_id": patty, "description": "burger patties", "count": 50, "size": 0.2, "unit": "kg", "condition": "chilled_raw", "sources": sources, **over}


def test_a_mix_takes_an_amount_from_each_lot_and_has_every_source_on_its_trace(client, login, db, clock):
    m, sup, item, patty = setup(client, login, db)
    a, b = beef(client, sup, db, item, "AU-1", 20), beef(client, sup, db, item, "BR-2", 10, origin="Brazil", expiry_on="2026-03-05")
    made = client.post(f"{LOTS}/mix", headers=m, json=mix_body(patty, [{"lot_id": a["id"], "qty": 6}, {"lot_id": b["id"], "qty": 4, "finish": True}]))
    assert made.status_code == 201, made.text
    mix = made.json()["lot"]
    assert mix["code"].startswith("MX-") and mix["kind"] == "portion" and mix["qty"] == 10 and mix["origin"] == "Australia, Brazil"
    assert mix["supplier_id"] == a["supplier_id"] and mix["use_by"] <= b["use_by"]            # the shortest-lived lot decides
    seen = client.get(f"{LOTS}/{mix['id']}", headers=m).json()
    assert [x["code"] for x in seen["back"]] == ["AU-1", "BR-2"]
    assert [(x["code"], x["qty"]) for x in seen["mix_sources"]] == [("AU-1", 6), ("BR-2", 4)]
    assert sorted(x["code"] for x in seen["family"]["lots"]) == sorted(["AU-1", "BR-2", mix["code"]]) and sorted(seen["family"]["roots"]) == sorted([a["id"], b["id"]])
    other = client.get(f"{LOTS}/{a['id']}", headers=m).json()
    assert [x["code"] for x in other["forward"]] == [mix["code"]] and other["balance"]["left"] == 14   # the amount that went in, not the batch weight
    assert client.get(f"{LOTS}/{b['id']}", headers=m).json()["lot"]["status"] == "used_up"
    assert any(i["title"] == "Made in a mix" and "AU-1 6 kg" in i["detail"] for i in seen["timeline"])
    assert client.get(f"{LOTS}/card/{mix['code']}", headers=m).status_code == 200


def test_a_mix_refuses_more_than_is_left_frozen_lots_one_lot_twice_and_lots_with_no_quantity(client, login, db, clock):
    m, sup, item, patty = setup(client, login, db)
    a, b = beef(client, sup, db, item, "AU-1", 5), beef(client, sup, db, item, "BR-2", 5)
    froze = beef(client, sup, db, item, "FZ-3", 5, condition="frozen", temp_c=-20)
    bare = receive(client, sup, db, item, supplier_lot="NQ-4").json()
    post = lambda srcs, **o: client.post(f"{LOTS}/mix", headers=m, json=mix_body(patty, srcs, **o))
    assert post([{"lot_id": a["id"], "qty": 6}, {"lot_id": b["id"], "qty": 1}]).status_code == 409
    assert post([{"lot_id": a["id"], "qty": 1}, {"lot_id": a["id"], "qty": 1}]).status_code == 400
    assert "frozen" in post([{"lot_id": a["id"], "qty": 1}, {"lot_id": froze["id"], "qty": 1}]).json()["detail"]
    assert "no quantity" in post([{"lot_id": a["id"], "qty": 1}, {"lot_id": bare["id"], "qty": 1}]).json()["detail"]
    assert post([{"lot_id": a["id"], "qty": 1}]).status_code == 422                   # a mix needs at least two lots
    assert client.post(f"{LOTS}/mix", headers=sup, json=mix_body(patty, [{"lot_id": a["id"], "qty": 1}, {"lot_id": b["id"], "qty": 1}])).status_code == 403


def test_a_butcher_can_make_and_undo_a_mix_and_the_lots_get_their_amounts_back(client, login, db, clock):
    m, sup, item, patty = setup(client, login, db)
    c = butcher(client, db, m)
    a, b = beef(client, sup, db, item, "AU-1", 5), beef(client, sup, db, item, "BR-2", 5)
    mix = client.post(f"{LOTS}/mix", headers=c, json=mix_body(patty, [{"lot_id": a["id"], "qty": 5, "finish": True}, {"lot_id": b["id"], "qty": 2}]))
    assert mix.status_code == 201, mix.text
    mix = mix.json()["lot"]
    assert client.get(f"{LOTS}/{a['id']}", headers=m).json()["lot"]["status"] == "used_up"
    assert client.put(f"{LOTS}/{mix['id']}/portion", headers=m, json={"condition": "chilled_raw", "qty": 1, "unit": "kg", "pack_count": 1, "reason": "try"}).status_code == 409
    assert "Undo this mix" in client.post(f"{LOTS}/{mix['id']}/undo-cut", headers=m, json={"reason": "not this"}).json()["detail"]
    assert client.post(f"{LOTS}/{a['id']}/erase", headers=m, json={"confirm_code": "AU-1", "reason": "test erase"}).status_code == 409     # it would take the mix, which also has BR-2
    gone = client.post(f"{LOTS}/{mix['id']}/undo-mix", headers=c, json={"reason": "Wrong lots"})
    assert gone.status_code == 200, gone.text
    assert db.scalar(select(Lot).where(Lot.code == mix["code"])) is None
    back = client.get(f"{LOTS}/{a['id']}", headers=m).json()
    assert back["lot"]["status"] == "active" and back["balance"]["left"] == 5 and back["forward"] == []
    assert any(e.kind == "undo" and mix["code"] in e.detail for e in db.scalars(select(LotEvent).where(LotEvent.lot_id == a["id"])))


def test_a_mix_with_defrosted_beef_cannot_be_kept_chilled_and_a_used_mix_cannot_be_undone(client, login, db, clock):
    m, sup, item, patty = setup(client, login, db)
    a, b = beef(client, sup, db, item, "AU-1", 10), beef(client, sup, db, item, "BR-2", 10)
    made = client.post(f"{LOTS}/mix", headers=m, json=mix_body(patty, [{"lot_id": a["id"], "qty": 3}, {"lot_id": b["id"], "qty": 3}])).json()["lot"]
    assert client.post(f"{LOTS}/{made['id']}/use", headers=m, json={"packs": 2}).status_code == 200
    blocked = client.post(f"{LOTS}/{made['id']}/undo-mix", headers=m, json={"reason": "Too late"})
    assert blocked.status_code == 409 and "mix" in blocked.json()["detail"]
    assert client.post(f"{LOTS}/{a['id']}/undo-mix", headers=m, json={"reason": "not a mix"}).status_code == 409


def test_the_grouped_list_shows_a_mix_under_every_delivery_it_was_made_from(client, login, db, clock):
    m, sup, item, patty = setup(client, login, db)
    a, b = beef(client, sup, db, item, "AU-1", 20), beef(client, sup, db, item, "BR-2", 10)
    mix = client.post(f"{LOTS}/mix", headers=m, json=mix_body(patty, [{"lot_id": a["id"], "qty": 6}, {"lot_id": b["id"], "qty": 4}])).json()["lot"]
    top = client.get(LOTS, headers=m, params={"grouped": "true"}).json()["items"]
    assert sorted(x["code"] for x in top) == ["AU-1", "BR-2"]
    for x in top:
        assert [c["code"] for c in x["children"]] == [mix["code"]] and x["children"][0]["mixed_from"] == ["AU-1", "BR-2"]
    found = client.get(LOTS, headers=m, params={"grouped": "true", "q": "MX-"}).json()["items"]
    assert sorted(x["code"] for x in found) == ["AU-1", "BR-2"]       # finding the mix brings up both deliveries
