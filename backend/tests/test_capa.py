from .helpers import MGR, STEWARD, SUP, loc_id
from .test_alerts import notes, run

WORK = {"correction": "Food discarded and the unit taken out of use", "root_cause": "The door seal was worn", "corrective": "Seal replaced by maintenance", "preventive": "Door seals added to the monthly check"}


def fail(client, login, level=None, stage="wash", value=40):
    m = login(MGR)
    eq = next(e for e in client.get("/api/monitoring/equipment", headers=login(STEWARD)).json() if e["code"] == "DW-MK-1")
    if level:
        assert client.put(f"/api/equipment/{eq['id']}", json={"control_level": level}, headers=m).status_code == 200
    sched = next(s for s in eq["schedules"] if s["stage"] == stage)
    r = client.post("/api/monitoring/readings", headers=login(STEWARD), json={"equipment_id": eq["id"], "schedule_id": sched["id"], "value": value, "corrective_action": "Refilled the tank"})
    assert r.status_code == 201, r.text
    return client.get("/api/capa", headers=m).json()


def test_a_failed_ccp_reading_opens_a_capa_and_the_next_failure_of_the_point_joins_it(client, login, db, clock):
    first = fail(client, login, "ccp")["items"]
    assert len(first) == 1 and first[0]["source"] == "monitoring" and first[0]["severity"] == "critical" and first[0]["status"] == "open" and first[0]["raised_by"] == "System"
    assert first[0]["number"].startswith("CAPA-") and first[0]["due_date"]
    assert notes(db, "capa_opened")
    again = fail(client, login, stage="final_rinse")["items"]
    assert len(again) == 1 and again[0]["occurrences"] == 2


def test_an_ordinary_one_off_failure_opens_no_capa(client, login, db, clock):
    assert fail(client, login)["items"] == []


def test_a_capa_is_written_up_sent_for_checking_and_closed_by_someone_who_did_not_do_the_work(client, login, db, clock):
    m, sup = login(MGR), login(SUP)
    made = client.post("/api/capa", json={"source": "complaint", "title": "Guest found plastic in the soup", "location_id": loc_id(db, "MK"), "severity": "high"}, headers=m)
    assert made.status_code == 201
    cid = made.json()["id"]
    assert client.post(f"/api/capa/{cid}/submit", headers=sup).status_code == 400  # nothing written yet
    done = client.put(f"/api/capa/{cid}", json={**WORK, "owner_id": made.json()["raised_by"] and None}, headers=sup)
    assert done.status_code == 200 and done.json()["status"] == "in_progress"
    assert client.post(f"/api/capa/{cid}/submit", headers=sup).json()["status"] == "awaiting_check"
    assert client.put(f"/api/capa/{cid}", json={"title": "Changed"}, headers=sup).status_code == 409  # with the checker now
    assert client.post(f"/api/capa/{cid}/verify", json={"decision": "approve", "note": "Seen it myself"}, headers=sup).status_code == 403  # their own work
    back = client.post(f"/api/capa/{cid}/verify", json={"decision": "reject", "note": "Show the new seal"}, headers=m)
    assert back.json()["status"] == "in_progress" and back.json()["verification_note"] == "Show the new seal" and notes(db, "capa_rejected")
    assert client.post(f"/api/capa/{cid}/submit", headers=sup).status_code == 200
    closed = client.post(f"/api/capa/{cid}/verify", json={"decision": "approve", "note": "New seal fitted and checked"}, headers=m).json()
    assert closed["status"] == "closed" and closed["verified_by"]
    assert client.get("/api/capa", headers=m).json()["counts"]["closed"] == 1


def test_only_people_who_review_monitoring_can_see_or_own_a_capa(client, login, db, clock):
    assert client.get("/api/capa", headers=login(STEWARD)).status_code == 403
    m = login(MGR)
    steward_id = client.get("/api/auth/me", headers=login(STEWARD)).json()["id"]
    body = {"source": "audit", "title": "Hand basin blocked", "location_id": loc_id(db, "MK"), "owner_id": steward_id}
    assert client.post("/api/capa", json=body, headers=m).status_code == 400


def test_an_overdue_capa_alerts_once_and_shows_in_the_register_report(client, login, db, clock):
    clock.set(2026, 3, 2, 8, 0)
    m = login(MGR)
    body = {"source": "pest", "title": "Droppings in dry store", "location_id": loc_id(db, "MK"), "due_date": "2026-03-03"}
    cid = client.post("/api/capa", json=body, headers=m).json()["id"]
    run(db, clock)
    assert notes(db, "capa_overdue") == []
    clock.advance(days=2)
    run(db, clock)
    run(db, clock)
    assert len(notes(db, "capa_overdue")) >= 1 and len({n.dedupe_key for n in notes(db, "capa_overdue")}) == 1
    assert client.get("/api/capa?overdue=true", headers=m).json()["items"][0]["id"] == cid
    doc = client.get("/api/reports/records/capa?date_from=2026-03-01&date_to=2026-03-31", headers=m).json()
    rows = [r for g in doc["groups"] for r in g["rows"]]
    assert rows and rows[0]["problem"] == "Droppings in dry store" and "overdue" in rows[0]["status"]


def test_what_was_done_at_once_is_taken_from_the_failed_readings_corrective_action_and_the_reading_links_to_the_capa(client, login, db, clock):
    item = fail(client, login, "ccp")["items"][0]
    assert item["correction"] == "Refilled the tank" and len(item["readings"]) == 1 and item["readings"][0]["text"] == "40 °C"
    listing = client.get("/api/monitoring/readings", headers=login(MGR)).json()["items"]
    assert [r["capa"]["number"] for r in listing if not r["passed"]] == [item["number"]]
    again = fail(client, login, stage="final_rinse")["items"][0]
    assert again["occurrences"] == 2 and len(again["readings"]) == 2 and again["correction"].count("Refilled the tank") == 1  # the same words are not written twice


def test_a_corrective_action_written_after_the_failure_is_added_to_its_capa(client, login, db, clock):
    m, steward = login(MGR), login(STEWARD)
    eq = next(e for e in client.get("/api/monitoring/equipment", headers=steward).json() if e["code"] == "DW-MK-1")
    client.put(f"/api/equipment/{eq['id']}", json={"control_level": "ccp"}, headers=m)
    sched = next(s for s in eq["schedules"] if s["stage"] == "wash")
    assert client.post("/api/monitoring/readings", headers=steward, json={"equipment_id": eq["id"], "schedule_id": sched["id"], "value": 40}).status_code == 201  # no action written yet
    assert client.get("/api/capa", headers=m).json()["items"][0]["correction"] == ""
    action = client.get("/api/monitoring/corrective-actions", headers=m).json()
    action_id = (action["items"] if isinstance(action, dict) else action)[0]["id"]
    assert client.post(f"/api/monitoring/corrective-actions/{action_id}/action", json={"action": "Drained and refilled the tank"}, headers=steward).status_code == 200
    assert client.get("/api/capa", headers=m).json()["items"][0]["correction"] == "Drained and refilled the tank"


def test_a_failure_while_it_waits_for_checking_sends_it_back(client, login, db, clock):
    sup = login(SUP)
    cid = fail(client, login, "ccp")["items"][0]["id"]
    assert client.put(f"/api/capa/{cid}", json=WORK, headers=sup).status_code == 200
    assert client.post(f"/api/capa/{cid}/submit", headers=sup).json()["status"] == "awaiting_check"
    back = fail(client, login, stage="final_rinse")["items"][0]
    assert back["status"] == "in_progress" and "Failed again" in back["verification_note"]


def test_only_a_manager_can_void_a_capa_and_a_voided_one_stays_in_the_log(client, login, db, clock):
    m, sup = login(MGR), login(SUP)
    cid = client.post("/api/capa", json={"source": "other", "title": "Raised by mistake", "location_id": loc_id(db, "MK")}, headers=sup).json()["id"]
    assert client.post(f"/api/capa/{cid}/void", json={"reason": "Duplicate of another"}, headers=sup).status_code == 403
    assert client.post(f"/api/capa/{cid}/void", json={"reason": "no"}, headers=m).status_code == 422
    done = client.post(f"/api/capa/{cid}/void", json={"reason": "Duplicate of another"}, headers=m).json()
    assert done["status"] == "void" and done["verification_note"] == "Duplicate of another"
    assert client.put(f"/api/capa/{cid}", json={"title": "Changed"}, headers=sup).status_code == 409
    assert client.post(f"/api/capa/{cid}/void", json={"reason": "Voiding twice"}, headers=m).status_code == 409
    assert client.get("/api/capa", headers=m).json()["counts"]["void"] == 1
    first = fail(client, login, "ccp")["items"]
    assert len(first) == 2  # a voided CAPA never takes a new failure in; this one opened its own


def test_a_capa_left_waiting_for_its_check_is_chased_every_day(client, login, db, clock):
    clock.set(2026, 3, 2, 8, 0)
    sup = login(SUP)
    cid = client.post("/api/capa", json={"source": "audit", "title": "Hand basin blocked", "location_id": loc_id(db, "MK")}, headers=login(MGR)).json()["id"]
    client.put(f"/api/capa/{cid}", json=WORK, headers=sup)
    client.post(f"/api/capa/{cid}/submit", headers=sup)
    run(db, clock)
    assert notes(db, "capa_check_late") == []  # only just sent
    clock.advance(hours=25)
    run(db, clock)
    run(db, clock)
    assert len({n.dedupe_key for n in notes(db, "capa_check_late")}) == 1
    clock.advance(days=1)
    run(db, clock)
    assert len({n.dedupe_key for n in notes(db, "capa_check_late")}) == 2


def test_a_capa_keeps_every_send_back_and_the_close_in_its_history(client, login, db, clock):
    m, sup = login(MGR), login(SUP)
    cid = client.post("/api/capa", json={"source": "audit", "title": "Hand basin blocked", "location_id": loc_id(db, "MK")}, headers=m).json()["id"]
    client.put(f"/api/capa/{cid}", json=WORK, headers=sup)
    for note in ("Show me the new seal", "Photo of the invoice is missing"):
        client.post(f"/api/capa/{cid}/submit", headers=sup)
        assert client.post(f"/api/capa/{cid}/verify", json={"decision": "reject", "note": note}, headers=m).status_code == 200
    client.post(f"/api/capa/{cid}/submit", headers=sup)
    done = client.post(f"/api/capa/{cid}/verify", json={"decision": "approve", "note": "All good now"}, headers=m).json()
    assert [(h["action"], h["note"]) for h in done["history"]] == [
        ("Sent for checking", ""), ("Sent back", "Show me the new seal"), ("Sent for checking", ""), ("Sent back", "Photo of the invoice is missing"),
        ("Sent for checking", ""), ("Closed: it worked", "All good now")]
    assert done["history"][1]["by"] and done["verification_note"] == "All good now"  # the card still shows the latest note


def test_a_capa_is_overdue_from_midnight_at_its_own_outlet_not_at_utc(client, login, db, clock):
    clock.set(2026, 3, 2, 21, 0)  # 01:00 on 3 March in Dubai, still 2 March in UTC
    m = login(MGR)
    made = client.post("/api/capa", json={"source": "audit", "title": "Due yesterday here", "location_id": loc_id(db, "MK"), "due_date": "2026-03-02"}, headers=m).json()
    assert made["overdue"] is True
    london = client.post("/api/capa", json={"source": "audit", "title": "Not due yet there", "location_id": loc_id(db, "RB"), "due_date": "2026-03-02"}, headers=m).json()
    assert london["overdue"] is False  # London is still on 2 March
    assert client.get("/api/dashboard", headers=m).json()["kpis"]["capa"]["overdue"] == 1
    run(db, clock)
    assert len(notes(db, "capa_overdue")) >= 1 and all(n.title.find("Due yesterday here") > 0 for n in notes(db, "capa_overdue"))


def test_rejecting_a_failed_reading_as_a_mistake_is_recorded_on_its_capa_and_asks_the_managers(client, login, db, clock):
    m = login(MGR)
    fail(client, login, "ccp")
    capa = client.get("/api/capa", headers=m).json()["items"][0]
    reading_id = capa["readings"][0]["id"]
    assert client.post("/api/monitoring/readings/reject", json={"reading_ids": [reading_id], "reason": "Typed 40 instead of 80"}, headers=m).json()["rejected"] == 1
    after = client.get(f"/api/capa/{capa['id']}", headers=m).json()
    assert after["readings"][0]["rejected"] is True and after["status"] == "open"
    assert after["history"][-1]["action"].startswith("A failed reading behind it was rejected") and after["history"][-1]["note"] == "Typed 40 instead of 80"
    assert notes(db, "capa_reading_rejected")
    assert client.post(f"/api/capa/{capa['id']}/void", json={"reason": "It was a typing mistake"}, headers=m).json()["status"] == "void"


def test_the_open_actions_list_says_which_check_failed_so_the_retest_goes_to_the_same_one(client, login, db, clock):
    m, steward = login(MGR), login(STEWARD)
    eq = next(e for e in client.get("/api/monitoring/equipment", headers=steward).json() if e["code"] == "DW-MK-1")
    sched = next(s for s in eq["schedules"] if s["stage"] == "wash")
    assert client.post("/api/monitoring/readings", headers=steward, json={"equipment_id": eq["id"], "schedule_id": sched["id"], "value": 40}).status_code == 201
    got = client.get("/api/monitoring/corrective-actions", headers=m).json()
    first = (got["items"] if isinstance(got, dict) else got)[0]
    assert first["schedule_id"] == sched["id"]


def test_no_retest_needed_waits_for_a_reviewer_and_raises_no_retest_alert(client, login, db, clock):
    m, steward = login(MGR), login(STEWARD)
    eq = next(e for e in client.get("/api/monitoring/equipment", headers=steward).json() if e["code"] == "DW-MK-1")
    sched = next(s for s in eq["schedules"] if s["stage"] == "wash")
    client.post("/api/monitoring/readings", headers=steward, json={"equipment_id": eq["id"], "schedule_id": sched["id"], "value": 40})
    got = client.get("/api/monitoring/corrective-actions", headers=m).json()
    action_id = (got["items"] if isinstance(got, dict) else got)[0]["id"]
    url = f"/api/monitoring/corrective-actions/{action_id}"
    assert client.post(f"{url}/no-retest", json={"reason": "Item was thrown away"}, headers=steward).status_code == 409  # the action comes first
    assert client.post(f"{url}/action", json={"action": "Discarded the load"}, headers=steward).status_code == 200
    assert client.post(f"{url}/no-retest", json={"reason": "no"}, headers=steward).status_code == 422
    waived = client.post(f"{url}/no-retest", json={"reason": "Item was thrown away"}, headers=steward)
    assert waived.status_code == 200 and waived.json()["status"] == "retest_waived" and waived.json()["retest_due_at"] is None
    assert client.post(f"{url}/decision", json={"decision": "approve"}, headers=steward).status_code == 403  # not their own
    assert client.post(f"{url}/decision", json={"decision": "approve"}, headers=m).json()["status"] == "resolved"
