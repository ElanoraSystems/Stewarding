import io
from datetime import date, timedelta

import pytest
from PIL import Image
from sqlalchemy import select

from app.models import Capa, Employee, EmployeeLocation, HygieneAnswer, Notification, User
from app.services import settings

from .helpers import MGR, STEWARD, STEWARD_RB, SUP, SUP_RB
from .test_alerts import notes, run


def png():
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 20, 30)).save(out, "PNG")
    return out.getvalue()


def sign(client, h):
    r = client.post("/api/uploads", files={"file": ("sig.png", png(), "image/png")}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["name"]


def emp_id(db, code):
    return db.scalar(select(Employee.id).where(Employee.employee_code == code))


def body(client, h, items, employee, bad=(), note="Not clean"):
    return {"employee_id": employee, "employee_signature": sign(client, h), "checker_signature": sign(client, h),
            "answers": [{"item_id": i["id"], "ok": i["id"] not in bad, "note": "" if i["id"] not in bad else note} for i in items]}


def test_the_list_starts_with_the_usual_points_and_only_checkers_see_it(client, login):
    items = client.get("/api/hygiene/items", headers=login(SUP)).json()
    assert len(items) == 8 and any(i["critical"] for i in items) and items[0]["label"].startswith("Clean uniform")
    assert client.get("/api/hygiene/items", headers=login(STEWARD)).status_code == 403


def test_a_signed_pass_marks_the_week_done_and_keeps_both_signatures_and_every_answer(client, login, db):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid = emp_id(db, "E004")
    before = client.get("/api/hygiene/week", headers=sup).json()
    assert before["counts"]["pending"] >= 1 and all(r["employee"] != "Sam Supervisor" for r in before["rows"])  # nobody checks themself
    made = client.post("/api/hygiene/checks", json=body(client, sup, items, sid), headers=sup)
    assert made.status_code == 201, made.text
    got = made.json()
    assert got["result"] == "pass" and got["checker"] == "Sam Supervisor" and len(got["answers"]) == 8 and got["employee_signature"] != got["checker_signature"]
    week = client.get("/api/hygiene/week", headers=sup).json()
    assert next(r for r in week["rows"] if r["employee_id"] == sid)["status"] == "pass"
    assert week["week_end"] == (date.fromisoformat(week["week_start"]) + timedelta(days=6)).isoformat() and week["week_start"] <= week["today"] <= week["week_end"]
    assert date.fromisoformat(week["remind_from"]).weekday() == 3  # the reminder day, Thursday by default
    assert client.get(f"/api/hygiene/checks?employee_id={sid}", headers=sup).json()[0]["id"] == got["id"]


def test_marking_no_needs_a_reason_and_a_critical_no_tells_the_manager_and_fails_the_check(client, login, db):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid = emp_id(db, "E004")
    critical = next(i["id"] for i in items if i["critical"])
    assert client.post("/api/hygiene/checks", json=body(client, sup, items, sid, bad={critical}, note=""), headers=sup).status_code == 422
    made = client.post("/api/hygiene/checks", json=body(client, sup, items, sid, bad={critical}), headers=sup)
    assert made.status_code == 201 and made.json()["result"] == "fail"
    assert next(r for r in client.get("/api/hygiene/week", headers=sup).json()["rows"] if r["employee_id"] == sid)["status"] == "fail"
    told = db.scalars(select(Notification).where(Notification.kind == "hygiene_failed")).all()
    assert told and told[0].priority == "high" and "critical" in told[0].title


def test_a_check_is_refused_when_it_is_incomplete_unsigned_or_signed_twice_with_one_signature(client, login, db):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid = emp_id(db, "E004")
    ok = body(client, sup, items, sid)
    assert client.post("/api/hygiene/checks", json={**ok, "answers": ok["answers"][:-1]}, headers=sup).status_code == 422
    assert client.post("/api/hygiene/checks", json={**ok, "answers": ok["answers"] + ok["answers"][:1]}, headers=sup).status_code == 422
    assert client.post("/api/hygiene/checks", json={**ok, "employee_signature": ok["checker_signature"]}, headers=sup).status_code == 422
    assert client.post("/api/hygiene/checks", json={**ok, "employee_signature": "f" * 32 + ".png"}, headers=sup).status_code == 422
    assert client.get("/api/hygiene/checks", headers=sup).json() == []


def test_a_checker_cannot_check_themself_or_someone_at_another_outlet(client, login, db):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    assert client.post("/api/hygiene/checks", json=body(client, sup, items, emp_id(db, "E002")), headers=sup).status_code == 404
    assert client.post("/api/hygiene/checks", json=body(client, sup, items, emp_id(db, "E006")), headers=sup).status_code == 404
    assert client.post("/api/hygiene/checks", json=body(client, sup, items, emp_id(db, "E004")), headers=sup).status_code == 201


def test_editing_the_list_never_changes_a_signed_check_and_only_a_manager_can_edit(client, login, db):
    m, sup = login(MGR), login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    made = client.post("/api/hygiene/checks", json=body(client, sup, items, emp_id(db, "E004")), headers=sup).json()
    assert client.post("/api/hygiene/items", json={"label": "Beard net on"}, headers=sup).status_code == 403
    first = items[0]
    assert client.patch(f"/api/hygiene/items/{first['id']}", json={"label": "Fresh uniform", "active": False}, headers=m).status_code == 200
    added = client.post("/api/hygiene/items", json={"label": "Beard net on", "critical": False}, headers=m)
    assert added.status_code == 201
    assert len(client.get("/api/hygiene/items", headers=sup).json()) == 8  # one hidden, one added
    old = client.get("/api/hygiene/checks", headers=sup).json()[0]
    assert old["id"] == made["id"] and old["answers"][0]["label"].startswith("Clean uniform")
    assert db.scalars(select(HygieneAnswer).where(HygieneAnswer.check_id == made["id"])).first().label.startswith("Clean uniform")
    assert client.get("/api/hygiene/week", headers=login(STEWARD_RB)).status_code == 403


def critical_id(items):
    return next(i["id"] for i in items if i["critical"])


def test_the_employee_gets_their_own_copy_and_pdf_and_nobody_else_does(client, login, db):
    sup, steward = login(SUP), login(STEWARD)
    items = client.get("/api/hygiene/items", headers=sup).json()
    made = client.post("/api/hygiene/checks", json=body(client, sup, items, emp_id(db, "E004")), headers=sup).json()
    told = notes(db, "hygiene_signed")
    assert len(told) == 1 and "passed" in told[0].title and told[0].link == "/my-hygiene"
    mine = client.get("/api/hygiene/mine", headers=steward).json()
    assert [c["id"] for c in mine] == [made["id"]] and mine[0]["checker"] == "Sam Supervisor"
    assert client.get("/api/hygiene/mine", headers=login(STEWARD_RB)).json() == []
    for h, code in ((steward, 200), (sup, 200), (login(STEWARD_RB), 404), (login(SUP_RB), 404)):
        r = client.get(f"/api/hygiene/checks/{made['id']}/pdf", headers=h)
        assert r.status_code == code, (h, r.text)
    assert client.get(f"/api/hygiene/checks/{made['id']}/pdf", headers=steward).content[:4] == b"%PDF"


def test_a_critical_failure_opens_one_capa_that_a_second_one_joins_and_a_minor_one_opens_none(client, login, db):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid = emp_id(db, "E004")
    minor = next(i["id"] for i in items if not i["critical"])
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid, bad={minor}), headers=sup)
    assert db.scalars(select(Capa).where(Capa.source == "hygiene")).all() == []
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid, bad={critical_id(items)}), headers=sup)
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid, bad={critical_id(items)}), headers=sup)
    db.expire_all()
    capas = db.scalars(select(Capa).where(Capa.source == "hygiene")).all()
    assert len(capas) == 1 and capas[0].occurrences == 2 and "Sid Steward" in capas[0].title and capas[0].status == "open"
    assert {n.link for n in notes(db, "capa_opened")} == {f"/capa?open={capas[0].id}"}  # the alert opens that CAPA, not the list


def test_supervisors_are_reminded_from_the_chosen_day_and_told_who_missed_last_week(client, login, db, clock):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    clock.set(2026, 3, 3, 9, 0)  # Tuesday
    run(db, clock)
    assert notes(db, "hygiene_due") == [] and notes(db, "hygiene_missed") == []
    client.post("/api/hygiene/checks", json=body(client, sup, items, emp_id(db, "E004")), headers=sup)  # only Sid is checked
    clock.set(2026, 3, 5, 9, 0)  # Thursday, the default reminder day
    run(db, clock)
    due = notes(db, "hygiene_due")
    assert due and all("still need this week's hygiene check" in n.title for n in due) and not any("Sid Steward" in (n.body or "") for n in due)
    before = len(due)
    run(db, clock)
    assert len(notes(db, "hygiene_due")) == before  # once a week
    clock.set(2026, 3, 9, 9, 0)  # the Monday after: this week's check was done for Sid only
    run(db, clock)
    missed = notes(db, "hygiene_missed")
    assert missed and all(n.priority == "high" for n in missed) and not any("Sid Steward" in (n.body or "") for n in missed)


def test_the_hygiene_register_lists_checks_and_who_was_not_checked_and_goes_in_the_inspector_pack(client, login, db):
    sup, m = login(SUP), login(MGR)
    items = client.get("/api/hygiene/items", headers=sup).json()
    client.post("/api/hygiene/checks", json=body(client, sup, items, emp_id(db, "E004"), bad={critical_id(items)}), headers=sup)
    day = client.get("/api/hygiene/week", headers=sup).json()["week_start"]
    rec = client.get("/api/reports/records/hygiene", params={"date_from": day, "date_to": day}, headers=m)
    assert rec.status_code == 200, rec.text
    groups = rec.json()["groups"]
    checks = next(g for g in groups if g["title"].startswith("Hygiene checks: ") and g["rows"])
    assert checks["rows"][0]["employee"] == "Sid Steward" and checks["rows"][0]["result"] == "Failed" and "(critical)" in checks["rows"][0]["failed"]
    assert any(g["title"].startswith("Not checked") for g in groups)
    assert client.get("/api/reports/records/hygiene/export", params={"fmt": "pdf", "date_from": day, "date_to": day}, headers=m).content[:4] == b"%PDF"
    pack = client.get("/api/reports/inspector-pack", params={"date_from": day, "date_to": day}, headers=m)
    assert pack.status_code == 200 and pack.content[:4] == b"%PDF"


def waive(client, h, employee, week, **extra):
    return client.post("/api/hygiene/waivers", json={"employee_id": employee, "week_start": week, "reason": "leave", **extra}, headers=h)


def row(client, h, employee, day=None):
    week = client.get("/api/hygiene/week", params={"day": day} if day else {}, headers=h).json()
    return next(r for r in week["rows"] if r["employee_id"] == employee), week


def test_each_person_shows_how_many_earlier_weeks_they_are_behind_and_which(client, login, db, clock):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid, bina = emp_id(db, "E004"), emp_id(db, "E005")
    clock.set(2026, 3, 3, 9, 0)
    assert row(client, sup, sid)[0]["weeks_behind"] == 0  # nobody has been checked yet, so nothing is counted as missed
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid), headers=sup)
    clock.set(2026, 3, 23, 9, 0)  # three weeks on: the weeks of 9 and 16 March were not done
    mine, week = row(client, sup, sid)
    assert mine["weeks_behind"] == 2 and mine["behind_weeks"] == ["2026-03-09", "2026-03-16"] and mine["status"] == "pending"
    assert row(client, sup, bina)[0]["weeks_behind"] == 3 and week["counts"]["behind"] >= 2
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid), headers=sup)  # a check now covers this week only
    assert row(client, sup, sid)[0]["weeks_behind"] == 2
    run(db, clock)
    told = [n for n in notes(db, "hygiene_missed") if "Sid Steward (2 weeks)" in (n.body or "")]
    assert told and all(n.priority == "high" for n in told)


def test_a_manager_or_checker_can_skip_weeks_with_a_reason_and_it_stops_the_nagging_and_can_be_undone(client, login, db, clock):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid, bina = emp_id(db, "E004"), emp_id(db, "E005")
    clock.set(2026, 3, 3, 9, 0)
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid), headers=sup)
    clock.set(2026, 3, 16, 9, 0)
    made = waive(client, sup, sid, "2026-03-09", weeks=2, note="Annual leave")  # this week and the one before
    assert made.status_code == 201 and made.json()["skipped"] == ["2026-03-09", "2026-03-16"]
    mine, _ = row(client, sup, sid)
    assert mine["status"] == "waived" and mine["waiver_reason"] == "On leave" and mine["waiver_note"] == "Annual leave" and mine["weeks_behind"] == 0
    assert row(client, sup, sid, "2026-03-09")[0]["status"] == "waived"
    clock.set(2026, 3, 19, 9, 0)  # the reminder day
    run(db, clock)
    assert not any("Sid Steward" in (n.body or "") for n in notes(db, "hygiene_due") + notes(db, "hygiene_missed"))
    assert any("Bina Steward" in (n.body or "") for n in notes(db, "hygiene_due"))
    again = waive(client, sup, sid, "2026-03-16")
    assert again.status_code == 409  # already skipped
    wid = mine["waiver_id"]
    assert client.post(f"/api/hygiene/waivers/{wid}/undo", headers=sup).status_code == 200
    assert row(client, sup, sid)[0]["status"] == "pending"
    assert client.post(f"/api/hygiene/waivers/{wid}/undo", headers=sup).status_code == 404
    assert waive(client, sup, sid, "2026-03-16").status_code == 201  # a voided week can be skipped again
    assert waive(client, sup, bina, "2026-03-16", weeks=1).status_code == 201


def test_skipping_is_refused_for_a_checked_week_the_future_the_wrong_person_or_an_unexplained_other(client, login, db, clock):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid = emp_id(db, "E004")
    clock.set(2026, 3, 3, 9, 0)
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid), headers=sup)
    assert waive(client, sup, sid, "2026-03-02").status_code == 409  # already checked that week
    assert waive(client, sup, sid, "2026-08-03").status_code == 422  # too far ahead
    assert waive(client, sup, sid, "2026-03-09").status_code == 201  # a planned holiday next week is fine
    assert waive(client, sup, sid, "2025-01-06").status_code == 422  # too long ago
    assert waive(client, sup, sid, "2026-03-02", reason="other").status_code == 422  # "other" needs a few words of why
    assert waive(client, sup, emp_id(db, "E006"), "2026-03-02").status_code == 404  # another outlet
    assert waive(client, sup, emp_id(db, "E002"), "2026-03-02").status_code == 404  # themself
    assert waive(client, login(STEWARD), sid, "2026-03-02").status_code == 403


def test_the_register_lists_skipped_weeks_with_who_and_why_and_how_many_weeks_each_unchecked_person_missed(client, login, db, clock):
    sup, m = login(SUP), login(MGR)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid, bina = emp_id(db, "E004"), emp_id(db, "E005")
    clock.set(2026, 3, 3, 9, 0)
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid), headers=sup)
    clock.set(2026, 3, 16, 9, 0)
    assert waive(client, sup, bina, "2026-03-09", reason="sick", note="Flu").status_code == 201
    rec = client.get("/api/reports/records/hygiene", params={"date_from": "2026-03-09", "date_to": "2026-03-16"}, headers=m).json()["groups"]
    skipped = next(g for g in rec if g["title"].startswith("Skipped in this period") and g["rows"])
    assert skipped["rows"][0]["employee"] == "Bina Steward" and skipped["rows"][0]["reason"] == "Off sick" and skipped["rows"][0]["note"] == "Flu" and skipped["rows"][0]["by"] == "Sam Supervisor"
    unchecked = next(g for g in rec if g["title"].startswith("Not checked in this period") and any(r["employee"] == "Sid Steward" for r in g["rows"]))
    assert next(r for r in unchecked["rows"] if r["employee"] == "Sid Steward")["weeks"] == 1
    assert not any(r["employee"] == "Bina Steward" for g in rec if g["title"].startswith("Not checked") for r in g["rows"])


def check_for(client, h, items, employee, week=None, **extra):
    payload = body(client, h, items, employee, **extra)
    if week:
        payload["week_start"] = week
    return client.post("/api/hygiene/checks", json=payload, headers=h)


def test_a_missed_week_can_still_be_checked_late_and_is_marked_late(client, login, db, clock):
    sup, m = login(SUP), login(MGR)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid, bina = emp_id(db, "E004"), emp_id(db, "E005")
    clock.set(2026, 3, 3, 9, 0)
    assert check_for(client, sup, items, sid).status_code == 201
    clock.set(2026, 3, 23, 9, 0)  # the weeks of 9 and 16 March were missed
    assert row(client, sup, sid)[0]["behind_weeks"] == ["2026-03-09", "2026-03-16"]
    late = check_for(client, sup, items, sid, week="2026-03-09")
    assert late.status_code == 201 and late.json()["late"] is True and late.json()["week_start"] == "2026-03-09" and late.json()["checked_on"] == "2026-03-23"
    assert row(client, sup, sid)[0]["behind_weeks"] == ["2026-03-16"]  # that gap is filled, the other is still open
    assert check_for(client, sup, items, sid).json()["late"] is False  # the current week is not late
    gone, _ = row(client, sup, sid, "2026-03-09")
    assert gone["status"] == "pass" and gone["late"] is True
    assert check_for(client, sup, items, sid, week="2026-03-09").status_code == 409  # that week now has its check
    assert check_for(client, sup, items, sid, week="2026-03-02").status_code == 409
    assert waive(client, sup, bina, "2026-03-16").status_code == 201
    assert check_for(client, sup, items, bina, week="2026-03-16").status_code == 409  # undo the skip first
    assert check_for(client, sup, items, sid, week="2026-03-30").status_code == 422  # not for a week that has not started
    assert check_for(client, sup, items, sid, week="2025-01-06").status_code == 422
    rec = client.get("/api/reports/records/hygiene", params={"date_from": "2026-03-23", "date_to": "2026-03-23"}, headers=m).json()["groups"]
    cells = [r["week"] for g in rec if g["title"].startswith("Hygiene checks") for r in g["rows"]]
    assert "09 Mar 2026 (late)" in cells and "23 Mar 2026" in cells
    pdf = client.get(f"/api/hygiene/checks/{late.json()['id']}/pdf", headers=sup)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


def test_any_week_can_be_listed_past_ones_as_missed_and_future_ones_as_upcoming(client, login, db, clock):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid, bina = emp_id(db, "E004"), emp_id(db, "E005")
    clock.set(2026, 3, 3, 9, 0)
    check_for(client, sup, items, sid)
    clock.set(2026, 3, 18, 9, 0)
    assert waive(client, sup, bina, "2026-03-23").status_code == 201  # next week: booked leave
    past, week = row(client, sup, bina, "2026-03-09")
    assert week["mode"] == "past" and past["status"] == "missed" and week["counts"]["missed"] >= 1
    nxt, week = row(client, sup, bina, "2026-03-23")
    assert week["mode"] == "future" and nxt["status"] == "waived" and row(client, sup, sid, "2026-03-23")[0]["status"] == "upcoming"
    assert week["week_start"] == "2026-03-23" and week["week_end"] == "2026-03-29"
    this, week = row(client, sup, sid, "2026-03-18")  # any day of the week finds that week
    assert week["mode"] == "current" and week["week_start"] == "2026-03-16" and this["status"] == "pending"
    assert row(client, sup, sid, "2026-03-02")[0]["status"] == "pass"


@pytest.fixture
def digital(monkeypatch):
    monkeypatch.setitem(settings.DEFAULTS, "hygiene.digital_signoff", 1)


def digital_body(items, employee, **extra):
    return {"employee_id": employee, "answers": [{"item_id": i["id"], "ok": True, "note": ""} for i in items], **extra}


def test_a_digital_check_needs_no_signature_records_who_made_it_and_waits_for_the_employee(client, login, db, digital):
    sup, steward = login(SUP), login(STEWARD)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid = emp_id(db, "E004")
    assert client.get("/api/hygiene/week", headers=sup).json()["digital"] is True
    made = client.post("/api/hygiene/checks", json=digital_body(items, sid), headers=sup)
    assert made.status_code == 201, made.text
    got = made.json()
    assert got["signoff"] == "digital" and got["response"] == "pending" and got["employee_signature"] == "" and got["checker_signature"] == ""
    assert got["checker"] == "Sam Supervisor" and got["checker_code"] == "E002" and got["checker_title"] == "Stewarding Supervisor"  # who made it comes from the login
    told = notes(db, "hygiene_signed")
    assert len(told) == 1 and "needs your answer" in told[0].title and told[0].priority == "high"
    assert next(r for r in client.get("/api/hygiene/week", headers=sup).json()["rows"] if r["employee_id"] == sid)["response"] == "pending"
    assert client.post(f"/api/hygiene/checks/{got['id']}/respond", json={"action": "acknowledge"}, headers=sup).status_code == 404  # only the employee answers
    assert client.post(f"/api/hygiene/checks/{got['id']}/respond", json={"action": "acknowledge"}, headers=login(STEWARD_RB)).status_code == 404
    done = client.post(f"/api/hygiene/checks/{got['id']}/respond", json={"action": "acknowledge"}, headers=steward)
    assert done.status_code == 200 and done.json()["response"] == "acknowledged" and done.json()["responded_at"]
    assert client.post(f"/api/hygiene/checks/{got['id']}/respond", json={"action": "dispute", "note": "Changed my mind"}, headers=steward).status_code == 409
    assert client.get("/api/hygiene/mine", headers=steward).json()[0]["response"] == "acknowledged"
    assert client.get(f"/api/hygiene/checks/{got['id']}/pdf", headers=steward).content[:4] == b"%PDF"


def test_the_employee_can_dispute_a_check_the_managers_are_told_and_only_a_manager_resolves_it(client, login, db, digital):
    sup, steward, m = login(SUP), login(STEWARD), login(MGR)
    items = client.get("/api/hygiene/items", headers=sup).json()
    made = client.post("/api/hygiene/checks", json=digital_body(items, emp_id(db, "E004")), headers=sup).json()
    assert client.post(f"/api/hygiene/checks/{made['id']}/respond", json={"action": "dispute", "note": "no"}, headers=steward).status_code == 422  # say why
    disputed = client.post(f"/api/hygiene/checks/{made['id']}/respond", json={"action": "dispute", "note": "My nails were fine, I had just washed"}, headers=steward)
    assert disputed.status_code == 200 and disputed.json()["response"] == "disputed"
    told = notes(db, "hygiene_disputed")
    assert told and all(n.priority == "high" and "My nails were fine" in (n.body or "") for n in told) and {db.get(User, n.user_id).email for n in told} >= {SUP, MGR}
    assert client.post(f"/api/hygiene/checks/{made['id']}/resolve", json={"note": "Spoke to both, rechecking"}, headers=sup).status_code == 403
    assert client.post(f"/api/hygiene/checks/{made['id']}/resolve", json={"note": "ok"}, headers=m).status_code == 422
    done = client.post(f"/api/hygiene/checks/{made['id']}/resolve", json={"note": "Spoke to both, rechecking"}, headers=m)
    assert done.status_code == 200 and done.json()["resolved_by"] == "Maya Manager" and done.json()["resolution_note"] == "Spoke to both, rechecking"
    assert client.post(f"/api/hygiene/checks/{made['id']}/resolve", json={"note": "Again please"}, headers=m).status_code == 404
    assert any("Disputed: My nails were fine" in r["response"] and r["response"].endswith("(resolved)")
               for g in client.get("/api/reports/records/hygiene", params={"date_from": done.json()["checked_on"], "date_to": done.json()["checked_on"]}, headers=m).json()["groups"] for r in g["rows"] if "response" in r)
    assert client.get(f"/api/hygiene/checks/{made['id']}/pdf", headers=steward).status_code == 200


def test_in_digital_mode_someone_with_no_login_still_signs_on_the_screen_and_a_check_keeps_the_mode_it_was_made_in(client, login, db, monkeypatch):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid = emp_id(db, "E004")
    drawn = client.post("/api/hygiene/checks", json=body(client, sup, items, sid), headers=sup).json()  # the default: both draw
    assert drawn["signoff"] == "signature" and drawn["response"] == "signed"
    monkeypatch.setitem(settings.DEFAULTS, "hygiene.digital_signoff", 1)
    nobody = Employee(employee_code="E900", full_name="Nia Nologin", job_title="Steward", status="active")
    db.add(nobody)
    db.flush()
    db.add(EmployeeLocation(employee_id=nobody.id, location_id=db.scalar(select(EmployeeLocation.location_id).where(EmployeeLocation.employee_id == sid))))  # at the checker's outlet
    db.commit()
    assert client.post("/api/hygiene/checks", json=digital_body(items, nobody.id), headers=sup).status_code == 422  # no login to answer on
    signed = client.post("/api/hygiene/checks", json=digital_body(items, nobody.id, employee_signature=sign(client, sup)), headers=sup)
    assert signed.status_code == 201 and signed.json()["signoff"] == "digital" and signed.json()["response"] == "signed" and signed.json()["checker_signature"] == ""
    assert client.get(f"/api/hygiene/checks/{signed.json()['id']}/pdf", headers=sup).status_code == 200
    assert next(c for c in client.get("/api/hygiene/checks", headers=sup).json() if c["id"] == drawn["id"])["signoff"] == "signature"  # the old one is unchanged
    assert next(r for r in client.get("/api/hygiene/week", headers=sup).json()["rows"] if r["employee_id"] == nobody.id)["has_login"] is False


def test_an_unanswered_digital_check_reminds_the_employee_once_after_two_days(client, login, db, clock, digital):
    sup = login(SUP)
    items = client.get("/api/hygiene/items", headers=sup).json()
    clock.set(2026, 3, 3, 9, 0)
    client.post("/api/hygiene/checks", json=digital_body(items, emp_id(db, "E004")), headers=sup)
    run(db, clock)
    assert notes(db, "hygiene_ack_due") == []
    clock.set(2026, 3, 6, 9, 0)
    run(db, clock)
    run(db, clock)
    due = notes(db, "hygiene_ack_due")
    assert len(due) == 1 and db.get(User, due[0].user_id).email == STEWARD and due[0].link == "/my-hygiene"


CDP_PERMISSIONS = ["dashboard.view", "attendance.self", "checklist.view", "checklist.complete", "temp.view", "temp.record", "notification.view", "training.view", "hygiene.check"]


def test_a_chef_de_partie_can_do_the_hygiene_checks_but_not_skip_resolve_or_review(client, login, db):
    from .test_custom_roles import hire, make_role
    m, sup = login(MGR), login(SUP)
    assert make_role(client, m, label="Chef de Partie", tier="steward", permissions=CDP_PERMISSIONS).status_code == 201
    cdp = hire(client, db, m, "chef_de_partie", "cdp@example.com", job_title="Chef de Partie")
    mods = {x["key"] for x in client.get("/api/auth/me", headers=cdp).json()["modules"]}
    assert "hygiene" in mods and not mods & {"compliance", "capa"}  # the checks, but none of the reviewer screens
    items = client.get("/api/hygiene/items", headers=cdp)
    assert items.status_code == 200
    items = items.json()
    week = client.get("/api/hygiene/week", headers=cdp).json()
    names = {r["employee"] for r in week["rows"]}
    assert "Sid Steward" in names and "Test Person" not in names  # others at their outlet, never themself
    sid = emp_id(db, "E004")
    boss = db.scalar(select(Employee).join(User, Employee.user_id == User.id).where(User.email == SUP))  # a supervisor at the same outlet
    assert boss and boss.id not in {r["employee_id"] for r in week["rows"]}  # never someone senior
    assert check_for(client, cdp, items, boss.id).status_code == 404
    made = check_for(client, cdp, items, sid)
    assert made.status_code == 201 and made.json()["checker"] == "Test Person"
    assert client.get(f"/api/hygiene/checks/{made.json()['id']}/pdf", headers=cdp).status_code == 200
    assert client.get("/api/hygiene/checks", headers=cdp).status_code == 200
    assert waive(client, cdp, sid, "2026-03-02").status_code == 403  # skipping a week is a reviewer's call
    assert client.post("/api/hygiene/waivers/1/undo", headers=cdp).status_code == 403
    assert client.post(f"/api/hygiene/checks/{made.json()['id']}/resolve", json={"note": "Looked into it"}, headers=cdp).status_code == 403
    assert client.post("/api/hygiene/items", json={"label": "Beard net on"}, headers=cdp).status_code == 403
    assert client.get("/api/compliance/people", headers=cdp).status_code == 403  # no review rights
    assert check_for(client, cdp, items, emp_id(db, "E006")).status_code == 404  # another outlet
    assert client.get("/api/hygiene/week", headers=login(STEWARD)).status_code == 403  # an ordinary steward still cannot
    assert check_for(client, sup, items, sid).status_code == 201  # supervisors are unaffected


def test_the_hygiene_permission_is_in_the_role_catalog_and_built_in_reviewers_have_it(client, login, db):
    catalog = client.get("/api/roles/catalog", headers=login(MGR)).json()
    assert any(p["key"] == "hygiene.check" for g in catalog["groups"] for p in g["permissions"])
    assert "hygiene.check" in client.get("/api/auth/me", headers=login(SUP)).json()["permissions"]
    assert "hygiene.check" not in client.get("/api/auth/me", headers=login(STEWARD)).json()["permissions"]


def test_a_person_whose_role_lacks_the_self_service_permission_can_still_open_and_sign_their_check(client, login, db, digital):
    from .test_custom_roles import hire, make_role
    m, sup = login(MGR), login(SUP)
    assert make_role(client, m, label="Plain", tier="steward", permissions=["dashboard.view"]).status_code == 201
    plain = hire(client, db, m, "plain", "plain.staff@example.com", full_name="Plain Staff")
    before = client.get("/api/auth/me", headers=plain).json()
    assert "my-hygiene" not in [x["key"] for x in before["modules"]]  # nothing to sign yet
    items = client.get("/api/hygiene/items", headers=sup).json()
    made = client.post("/api/hygiene/checks", json=digital_body(items, before["employee"]["id"]), headers=sup)
    assert made.status_code == 201, made.text
    assert "my-hygiene" in [x["key"] for x in client.get("/api/auth/me", headers=plain).json()["modules"]]
    assert client.get("/api/hygiene/mine", headers=plain).json()[0]["response"] == "pending"
    done = client.post(f"/api/hygiene/checks/{made.json()['id']}/respond", json={"action": "acknowledge"}, headers=plain)
    assert done.status_code == 200 and done.json()["response"] == "acknowledged"


def test_the_hygiene_report_has_tick_charts_for_every_week_and_every_point_so_a_missed_past_week_shows(client, login, db, clock):
    sup, m = login(SUP), login(MGR)
    items = client.get("/api/hygiene/items", headers=sup).json()
    sid = emp_id(db, "E004")
    clock.set(2026, 3, 3, 9, 0)
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid, bad={critical_id(items)}), headers=sup)  # week of 2 March: failed
    clock.set(2026, 3, 23, 9, 0)  # the weeks of 9 and 16 March are not done
    client.post("/api/hygiene/checks", json=body(client, sup, items, sid), headers=sup)  # week of 23 March: passed
    rec = client.get("/api/reports/records/hygiene", params={"date_from": "2026-03-02", "date_to": "2026-03-29"}, headers=m)
    assert rec.status_code == 200, rec.text
    groups = rec.json()["groups"]
    weekly = next(g for g in groups if g["title"].startswith("Weekly checks chart") and any(r["task"] == "Sid Steward" for r in g["rows"]))
    sid_row = next(r for r in weekly["rows"] if r["task"] == "Sid Steward")
    assert [sid_row[f"d{i}"]["s"] for i in range(4)] == ["fail", "miss", "miss", "ok"]
    points = next(g for g in groups if g["title"].startswith("Points checked chart") and any(r["task"] == "Sid Steward" for r in g["rows"]))
    cells = [next(r for r in points["rows"] if r["task"] == "Sid Steward")[c[0]]["s"] for c in points["columns"][1:]]
    assert "fail" in cells and "ok" in cells
    for fmt in ("pdf", "xlsx", "csv"):
        out = client.get("/api/reports/records/hygiene/export", params={"fmt": fmt, "date_from": "2026-03-02", "date_to": "2026-03-29"}, headers=m)
        assert out.status_code == 200, (fmt, out.text)
