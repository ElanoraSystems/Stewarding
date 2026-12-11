"""Weekly personal hygiene checks: the starter list of things checked and which week a day belongs to."""
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import timeutil
from ..models import Capa, Employee, EmployeeLocation, HygieneAnswer, HygieneCheck, HygieneItem, HygieneWaiver, Location
from ..permissions import MANAGER, SUPERVISOR
from . import capa
from .notify import notify, recipients
from .reference import user_names
from .settings import get_setting

STARTER = [  # (what the checker looks at, a "No" means off food work)
    ("Clean uniform and apron", False), ("Hair covered or tied back", False), ("Hands washed, nails short and clean, no nail polish", True),
    ("No jewellery or watch", False), ("No cuts or sores, or covered with a blue plaster", True), ("No illness symptoms today", True),
    ("Clean closed shoes", False), ("Health card is valid", True),
]


def is_late(check: HygieneCheck) -> bool:
    """A check made after the week it counts for had ended."""
    return check.checked_on > check.week_start + timedelta(days=6)


ACK_REMIND_DAYS = 2  # a digital check nobody has answered after this long is flagged to the employee again


def response_text(c: HygieneCheck) -> str:
    """How the employee stands on a check, in words for the register and the PDF."""
    if c.response == "pending":
        return "Awaiting acknowledgement"
    if c.response == "acknowledged":
        return f"Acknowledged {c.responded_at:%d %b %Y}" if c.responded_at else "Acknowledged"
    if c.response == "disputed":
        return f"Disputed: {c.response_note}" + (" (resolved)" if c.resolved_at else " (open)")
    return "Signed"


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


LOOKBACK_WEEKS = 12  # how far back a missed week is counted, can be skipped or can still be checked late
AHEAD_WEEKS = 12  # how far ahead a week can be skipped, for a planned holiday
REASONS = {"leave": "On leave", "sick": "Off sick", "not_working": "Not working", "other": "Other"}


def waivers(db: Session, begin: date, end: date, employee_ids: list[int] | None = None) -> dict[tuple[int, date], HygieneWaiver]:
    """The live waivers for weeks from `begin` to `end`, by employee and week."""
    query = select(HygieneWaiver).where(HygieneWaiver.voided_at.is_(None), HygieneWaiver.week_start >= begin, HygieneWaiver.week_start <= end)
    if employee_ids is not None:
        query = query.where(HygieneWaiver.employee_id.in_(employee_ids))
    return {(w.employee_id, w.week_start): w for w in db.scalars(query)}


def behind(db: Session, staff: list[Employee], current: date) -> dict[int, list[date]]:
    """For each employee the earlier weeks (oldest first, at most the last 12) with no check and no waiver.
    Counting starts the week the first check was ever made, and the week someone joined, so nobody is behind for weeks before they could be checked."""
    first = db.scalar(select(func.min(HygieneCheck.week_start)))
    if first is None or not staff:
        return {}
    floor = max(first, current - timedelta(weeks=LOOKBACK_WEEKS))
    ids = [e.id for e in staff]
    done = set(db.execute(select(HygieneCheck.employee_id, HygieneCheck.week_start).where(HygieneCheck.employee_id.in_(ids), HygieneCheck.week_start >= floor)).all())
    done |= set(waivers(db, floor, current, ids))
    out: dict[int, list[date]] = {}
    for e in staff:
        weeks = [floor + timedelta(weeks=k) for k in range((current - floor).days // 7)]
        late = [w for w in weeks if (e.id, w) not in done and (e.date_joined is None or e.date_joined <= w + timedelta(days=6))]
        if late:
            out[e.id] = late
    return out


def items(db: Session, everything: bool = False) -> list[HygieneItem]:
    """The list in order; the starter list is added the first time it is asked for."""
    if db.scalar(select(HygieneItem.id).limit(1)) is None:
        db.add_all(HygieneItem(label=label, critical=critical, position=i) for i, (label, critical) in enumerate(STARTER, 1))
        db.commit()
    query = select(HygieneItem).order_by(HygieneItem.position, HygieneItem.id)
    return list(db.scalars(query if everything else query.where(HygieneItem.active.is_(True))))


def staff_at(db: Session, location_id: int) -> list[Employee]:
    """The active employees tied to an outlet."""
    return list(db.scalars(select(Employee).join(EmployeeLocation, EmployeeLocation.employee_id == Employee.id)
                           .where(EmployeeLocation.location_id == location_id, Employee.status == "active").order_by(Employee.full_name)))


def open_capa(db: Session, emp: Employee, check: HygieneCheck, failed: list[HygieneAnswer], now: datetime) -> Capa:
    """A critical point that failed opens a CAPA; a further critical failure of the same person joins the one that is still open."""
    title = f"{emp.full_name}: personal hygiene check failed"
    what = "; ".join(f"{a.label}: {a.note}" for a in failed)
    live = db.scalar(select(Capa).where(Capa.source == "hygiene", Capa.title == title, Capa.status.in_(capa.LIVE)))
    if live:
        live.occurrences += 1
        live.description = f"{live.description}\n{check.checked_on:%d %b %Y}: {what}"
        return live
    row = Capa(source="hygiene", title=title, severity="high", location_id=check.location_id, raised_by=check.checker_id, raised_at=now,
               due_date=capa.due_in(db, check.location_id, now, 2), description=f"{check.checked_on:%d %b %Y}: {what}")
    db.add(row)
    db.flush()
    notify(db, recipients(db, check.location_id, MANAGER, SUPERVISOR), "capa_opened", f"{capa.number(row)} opened: {title}", key=f"capa:{row.id}",
           body="Decide whether they stay off food work, and write what was done and how it will be prevented.", priority="high", location_id=check.location_id, link=f"/capa?open={row.id}")
    return row


def alerts(db: Session, now: datetime) -> int:
    """Once a week per outlet from the chosen day: who still needs this week's check. At the start of each week: who is behind, and by how many weeks."""
    made, due_day = 0, get_setting(db, "hygiene.due_weekday")
    for loc in db.scalars(select(Location).where(Location.active.is_(True))):
        today = timeutil.local_date(now, loc.timezone)
        start = week_start(today)
        staff = staff_at(db, loc.id)
        if not staff:
            continue
        if today.weekday() >= due_day:
            done = set(db.scalars(select(HygieneCheck.employee_id).where(HygieneCheck.week_start == start))) | {e for e, _ in waivers(db, start, start)}
            late = [e for e in staff if e.id not in done and (e.date_joined is None or e.date_joined <= start + timedelta(days=6))]
            if late:
                made += notify(db, recipients(db, loc.id, SUPERVISOR, MANAGER), "hygiene_due", f"{len(late)} at {loc.name} still need this week's hygiene check", key=f"hygiene-due:{loc.id}:{start}",
                               body=", ".join(e.full_name for e in late[:8]) + (" and more" if len(late) > 8 else ""), priority="normal", location_id=loc.id, link="/hygiene")
        gaps = behind(db, staff, start)
        if gaps:
            names = {e.id: e.full_name for e in staff}
            who = [f"{names[i]} ({len(w)} week{'s' if len(w) > 1 else ''})" for i, w in sorted(gaps.items(), key=lambda kv: -len(kv[1]))]
            made += notify(db, recipients(db, loc.id, SUPERVISOR, MANAGER), "hygiene_missed", f"{len(gaps)} at {loc.name} are behind on their hygiene check",
                           key=f"hygiene-missed:{loc.id}:{start}", body=", ".join(who[:8]) + (" and more" if len(who) > 8 else ""), priority="high", location_id=loc.id, link="/hygiene")
    for check in db.scalars(select(HygieneCheck).where(HygieneCheck.response == "pending", HygieneCheck.checked_on <= now.date() - timedelta(days=ACK_REMIND_DAYS))):
        emp = db.get(Employee, check.employee_id)
        if emp and emp.user_id:
            made += notify(db, [emp.user_id], "hygiene_ack_due", "Your hygiene check is still waiting for your answer", key=f"hygiene-ack:{check.id}",
                           body="Open it to acknowledge it, or to say you do not agree.", priority="high", location_id=check.location_id, link="/my-hygiene")
    return made

CHART_KEY = "Key: tick = passed, amber tick = passed late, cross = failed, ! = missed (no check and not skipped), W = skipped, - = not due"
POINTS_KEY = "Key: tick = passed every time in the period, cross = failed at least once (the number is how many times), - = not checked"
WEEKS_PER_CHART = 20


def _initials(name: str, legend: dict[str, str]) -> str:
    base = "".join(part[0] for part in name.split()[:2]).upper() or "?"
    code, n = base, 2
    while legend.get(code, name) != name:
        code, n = f"{base}{n}", n + 1
    legend[code] = name
    return code


def charts(db: Session, place: int, name: str, staff: list[Employee], day_from: date, day_to: date, today: date) -> list[dict]:
    """Tick charts for an outlet: each person against each week of the period (so a missed week in the past shows), and each person against each point checked."""
    first, last = week_start(day_from), min(week_start(day_to), week_start(today))
    weeks = [first + timedelta(weeks=k) for k in range((last - first).days // 7 + 1)] if first <= last else []
    ids = [e.id for e in staff]
    if not staff or not ids:
        return []
    checks: dict[tuple[int, date], HygieneCheck] = {}
    for c in db.scalars(select(HygieneCheck).where(HygieneCheck.employee_id.in_(ids), HygieneCheck.week_start >= first, HygieneCheck.week_start <= max(last, first)).order_by(HygieneCheck.id)):
        checks[(c.employee_id, c.week_start)] = c  # the latest check of the week
    skipped = waivers(db, first, max(last, first), ids)
    who = user_names(db)
    legend: dict[str, str] = {}
    out: list[dict] = []
    for start in range(0, len(weeks), WEEKS_PER_CHART):
        block = weeks[start:start + WEEKS_PER_CHART]
        rows, counts = [], {"ok": 0, "fail": 0, "miss": 0, "waived": 0}
        for e in staff:
            row: dict = {"task": e.full_name}
            for i, w in enumerate(block):
                c = checks.get((e.id, w))
                if c:
                    state = "fail" if c.result == "fail" else "pending" if is_late(c) else "ok"
                    row[f"d{i}"] = {"s": state, "by": _initials(who.get(c.checker_id, ""), legend) if who.get(c.checker_id) else ""}
                    counts["fail" if c.result == "fail" else "ok"] += 1
                elif (e.id, w) in skipped:
                    row[f"d{i}"] = {"s": "waived"}
                    counts["waived"] += 1
                elif e.date_joined is not None and e.date_joined > w + timedelta(days=6):
                    row[f"d{i}"] = {"s": "na"}
                elif w == week_start(today):
                    row[f"d{i}"] = {"s": "na"}  # this week is still open
                else:
                    row[f"d{i}"] = {"s": "miss"}
                    counts["miss"] += 1
            rows.append(row)
        span = f"{block[0].strftime('%d %b %Y')} to {block[-1].strftime('%d %b %Y')}"
        out.append({"title": f"Weekly checks chart: {name}" + (f" ({span})" if len(weeks) > WEEKS_PER_CHART else ""), "layout": "chart", "legend": CHART_KEY,
                    "meta": [("Location", name), ("Columns", "Each column is a week, shown by its Monday"), ("Checked by", ", ".join(f"{k} = {v}" for k, v in sorted(legend.items())) or "-")],
                    "columns": [("task", "Employee")] + [(f"d{i}", f"{w.strftime('%d')}\n{w.strftime('%b')}") for i, w in enumerate(block)], "rows": rows,
                    "totals": [("Passed", counts["ok"]), ("Failed", counts["fail"]), ("Missed", counts["miss"]), ("Skipped", counts["waived"])]})
    answers: dict[tuple[int, str], list[HygieneAnswer]] = {}
    order: list[str] = []
    in_period = [c for c in db.scalars(select(HygieneCheck).where(HygieneCheck.employee_id.in_(ids), HygieneCheck.week_start >= first, HygieneCheck.week_start <= max(last, first)))]
    by_id = {c.id: c for c in in_period}
    for a in db.scalars(select(HygieneAnswer).where(HygieneAnswer.check_id.in_(list(by_id))).order_by(HygieneAnswer.id)):
        if a.label not in order:
            order.append(a.label)
        answers.setdefault((by_id[a.check_id].employee_id, a.label), []).append(a)
    if order:
        columns = [("task", "Employee")] + [(f"d{i}", str(i + 1)) for i in range(len(order))]
        rows = []
        for e in staff:
            row = {"task": e.full_name}
            for i, label in enumerate(order):
                given = answers.get((e.id, label))
                bad = sum(not a.ok for a in given) if given else 0
                row[f"d{i}"] = {"s": "na"} if not given else {"s": "fail", "by": str(bad) if bad > 1 else ""} if bad else {"s": "ok"}
            rows.append(row)
        out.append({"title": f"Points checked chart: {name}", "layout": "chart", "legend": POINTS_KEY,
                    "meta": [("Location", name), ("Points", "; ".join(f"{i + 1} = {label}" for i, label in enumerate(order)))],
                    "columns": columns, "rows": rows, "totals": [("Employees", len(rows)), ("Points", len(order))]})
    return out


def groups(db: Session, locations: list[Location], day_from: date, day_to: date) -> list[dict]:
    """The register: every check in the period per outlet, then who was not checked at all in it."""
    who = user_names(db)
    out, places = [], [(loc.id, loc.name) for loc in locations]
    if db.scalar(select(HygieneCheck.id).where(HygieneCheck.location_id.is_(None), HygieneCheck.checked_on >= day_from, HygieneCheck.checked_on <= day_to).limit(1)):
        places.append((None, "Not tied to an outlet"))
    for place, name in places:
        query = select(HygieneCheck).where(HygieneCheck.checked_on >= day_from, HygieneCheck.checked_on <= day_to).order_by(HygieneCheck.checked_on, HygieneCheck.id)
        checks = list(db.scalars(query.where(HygieneCheck.location_id == place) if place else query.where(HygieneCheck.location_id.is_(None))))
        answers: dict[int, list[HygieneAnswer]] = {}
        for a in db.scalars(select(HygieneAnswer).where(HygieneAnswer.check_id.in_([c.id for c in checks]), HygieneAnswer.ok.is_(False))):
            answers.setdefault(a.check_id, []).append(a)
        names = {e.id: e.full_name for e in db.scalars(select(Employee).where(Employee.id.in_({c.employee_id for c in checks})))}
        rows = [{"date": c.checked_on.strftime("%d %b %Y"), "week": c.week_start.strftime("%d %b %Y") + (" (late)" if is_late(c) else ""), "employee": names.get(c.employee_id, ""), "checker": who.get(c.checker_id, ""), "result": "Passed" if c.result == "pass" else "Failed",
                 "failed": "; ".join(f"{a.label}{' (critical)' if a.critical else ''}: {a.note}" for a in answers.get(c.id, [])), "notes": c.notes, "response": response_text(c),
                 "_tone": ({} if c.result == "pass" else {"result": "bad"}) | ({"response": "bad"} if c.response == "disputed" and not c.resolved_at else {"response": "warn"} if c.response == "pending" else {})} for c in checks]
        out.append({"title": f"Hygiene checks: {name}", "meta": [], "columns": [("date", "Date"), ("week", "For the week of"), ("employee", "Employee"), ("checker", "Checked by"), ("result", "Result"), ("failed", "Points failed"), ("response", "Employee response"), ("notes", "Notes")],
                    "rows": rows, "totals": [("Checks", len(rows)), ("Passed", sum(r["result"] == "Passed" for r in rows)), ("Failed", sum(r["result"] == "Failed" for r in rows))],
                    "empty": "No hygiene checks in this period."})
        if place:
            seen, staff = {c.employee_id for c in checks}, staff_at(db, place)
            out = [*out[:-1], *charts(db, place, name, staff, day_from, day_to, timeutil.utc_now().date()), out[-1]]  # the charts come first, then the list
            skips = sorted(waivers(db, week_start(day_from), day_to, [e.id for e in staff]).values(), key=lambda w: (w.week_start, w.id))
            skipped = {w.employee_id for w in skips}
            gaps = behind(db, staff, week_start(timeutil.utc_now().date()))
            missing = [{"employee": e.full_name, "job_title": e.job_title, "weeks": len(gaps.get(e.id, [])), "_tone": {"employee": "bad"}} for e in staff if e.id not in seen and e.id not in skipped]
            if missing:
                out.append({"title": f"Not checked in this period: {name}", "meta": [("Weeks missed", "counted to today, up to the last 12 weeks, not counting skipped weeks")],
                            "columns": [("employee", "Employee"), ("job_title", "Job title"), ("weeks", "Weeks missed")], "rows": missing, "totals": [("Not checked", len(missing))], "empty": ""})
            if skips:
                named = {e.id: e.full_name for e in staff}
                rows = [{"employee": named[w.employee_id], "week": w.week_start.strftime("%d %b %Y"), "reason": REASONS.get(w.reason, w.reason), "note": w.note, "by": who.get(w.waived_by, "")} for w in skips]
                out.append({"title": f"Skipped in this period: {name}", "meta": [], "columns": [("employee", "Employee"), ("week", "Week of"), ("reason", "Reason"), ("note", "Note"), ("by", "Skipped by")],
                            "rows": rows, "totals": [("Skipped", len(rows))], "empty": ""})
    return out


def check_pdf_doc(db: Session, check: HygieneCheck, emp: Employee, answers: list[HygieneAnswer], checker: str, now: datetime) -> dict:
    """One signed check laid out as a record, with both signatures, for the PDF."""
    from .organization import report_identity, stamp

    day = check.checked_on.strftime("%d %b %Y")
    place = db.get(Location, check.location_id) if check.location_id else None
    identity = report_identity(db)
    rows = [{"point": a.label + (" (critical)" if a.critical else ""), "answer": "Yes" if a.ok else "No", "note": a.note, "_tone": {} if a.ok else {"answer": "bad"}} for a in answers]
    stamp_at = check.created_at.strftime("%d %b %Y %H:%M UTC")
    if check.signoff == "digital":
        boss = db.scalar(select(Employee).where(Employee.user_id == check.checker_id))
        who_checks = f"{checker} (checker" + (f", ID {boss.employee_code}, {boss.job_title}" if boss else "") + ")"
        if check.response == "signed":  # no login to answer on, so they signed on the screen
            theirs = {"who": f"{emp.full_name} (employee)", "value": check.employee_signature, "how": "Signed on the screen", "when": stamp_at}
        else:
            how = {"pending": "Awaiting acknowledgement", "acknowledged": "Acknowledged from their own login", "disputed": f"Does not agree: {check.response_note}"}[check.response]
            if check.resolved_at:
                how += f". Resolved by {user_names(db).get(check.resolved_by, '')} on {check.resolved_at:%d %b %Y}: {check.resolution_note}"
            theirs = {"who": f"{emp.full_name} (employee)", "value": "", "how": how, "when": check.responded_at.strftime("%d %b %Y %H:%M UTC") if check.responded_at else ""}
        signed = [{"who": who_checks, "value": "", "how": "Recorded digitally from their login", "when": stamp_at}, theirs]
    else:
        signed = [{"who": f"{emp.full_name} (employee)", "value": check.employee_signature, "how": "Signed on the screen", "when": stamp_at},
                  {"who": f"{checker} (checker)", "value": check.checker_signature, "how": "Signed on the screen", "when": stamp_at}]
    cols = [("who", "Signed by")] + ([("value", "Signature")] if any(r["value"] for r in signed) else []) + [("how", "How"), ("when", "When")]
    return {"kind": "hygiene_check", "title": "Personal Hygiene Check", "period": {"label": day, "from": check.checked_on.isoformat(), "to": check.checked_on.isoformat()},
            "locations": [place.name] if place else [], "prepared_by": checker, "generated_at": stamp(now, identity["timezone"]), "organization": identity,
            "groups": [{"title": f"{emp.full_name}: {'Passed' if check.result == 'pass' else 'Failed'}", "meta": [("Job title", emp.job_title), ("For the week of", check.week_start.strftime("%d %b %Y") + (" (late check)" if is_late(check) else ""))],
                        "columns": [("point", "Point checked"), ("answer", "Yes / No"), ("note", "What was wrong")], "rows": rows,
                        "totals": [("Points", len(rows)), ("Not met", sum(not a.ok for a in answers))], "empty": ""},
                       {"title": "Sign-off", "meta": [], "columns": cols, "rows": signed, "totals": [], "empty": ""}]}
