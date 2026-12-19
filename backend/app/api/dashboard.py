from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .. import timeutil
from ..db import get_db
from ..deps import check_location, permissions_of, require, role_names, scoped_locations
from ..models import (Capa, AttendanceRecord, BreakageIncident, ChecklistInstance, ChecklistTask, CorrectiveAction, Equipment,
                      InventoryTransfer, Location, Probe, TemperatureReading, User)
from ..permissions import STEWARD
from ..services import approvers, calibration, capa as capa_svc, compliance, metrics
from ..services.checklists import OPEN, effective_status, overdue_after
from ..services.settings import get_setting
from ..services.summary import grouped, pending_items
from ..services.visibility import hidden_points, hidden_templates
from ..services.monitoring import CLOSED_ACTIONS, due_checks, failure_count, failure_counts, may_record, ready_for_approval

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


def _range(date_from: date | None, date_to: date | None, today: date) -> tuple[date, date]:
    end = date_to or today
    return date_from or end - timedelta(days=13), end


def _percent_block(stats: dict) -> dict:
    return {"numerator": stats["numerator"], "denominator": stats["denominator"], "percent": stats["percent"]}


def _sum_compliance(stats_list: list[dict]) -> dict:
    counts: Counter = Counter()
    for s in stats_list:
        counts.update(s["counts"])
    return {**metrics.compliance(counts), "counts": dict(counts)}


def _equipment_attention(db: Session, scope: set[int] | None, location_id: int | None, now: datetime, hidden: set[int] | None = None) -> int:
    stmt = select(Equipment).where(Equipment.active.is_(True))
    if hidden:
        stmt = stmt.where(Equipment.id.not_in(hidden))
    if location_id is not None:
        stmt = stmt.where(Equipment.location_id == location_id)
    elif scope is not None:
        stmt = stmt.where(Equipment.location_id.in_(scope))
    limit = get_setting(db, "temp.repeat_failure_count")
    points = list(db.scalars(stmt))
    failures = failure_counts(db, [eq.id for eq in points], now)
    return sum(1 for eq in points if eq.status != "operational" or failures.get(eq.id, 0) >= limit)


DASHBOARD_DAYS = 93


def _capa_counts(db: Session, scoped, now: datetime) -> dict:
    """CAPAs still to be put right, and how many of them are past their due date or waiting for their check."""
    live = db.scalars(scoped(select(Capa).where(Capa.status.in_(("open", "in_progress", "awaiting_check"))), Capa.location_id)).all()
    zone_of = capa_svc.zones(db)
    return {"open": len(live), "overdue": sum(1 for c in live if capa_svc.is_overdue(c, capa_svc.today_at(zone_of, c.location_id, now))), "awaiting_check": sum(1 for c in live if c.status == "awaiting_check")}


def _manager_view(db: Session, user: User, now: datetime, location_id: int | None, date_from, date_to,
                  employee_id: int | None, equipment_id: int | None, task_status: str | None) -> dict:
    scope = scoped_locations(user, db)
    no_templates, no_points = hidden_templates(db, user), hidden_points(db, user)  # what this person's job title does not see is left out of every number and chart
    today_wins = metrics.windows_by(db, now, scope, location_id, lambda t: (t, t))
    week_wins = metrics.windows_by(db, now, scope, location_id, metrics.week_of)
    first = today_wins[0].today if today_wins else timeutil.local_date(now, "UTC")
    d_from, d_to = _range(date_from, date_to, first)
    if (d_to - d_from).days >= DASHBOARD_DAYS:
        raise ValueError(f"The dashboard covers at most {DASHBOARD_DAYS} days; use the reports for longer periods")
    range_wins = metrics.windows(db, now, scope, location_id, d_from, d_to)

    attendance = [metrics.attendance_stats(db, w, now) for w in today_wins]
    scheduled = sum(a["scheduled"] for a in attendance)
    present = sum(a["present"] for a in attendance)
    on_duty_stmt = select(func.count()).select_from(AttendanceRecord).where(AttendanceRecord.open_flag == 1)
    if location_id is not None:
        on_duty_stmt = on_duty_stmt.where(AttendanceRecord.location_id == location_id)
    elif scope is not None:
        on_duty_stmt = on_duty_stmt.where(AttendanceRecord.location_id.in_(scope))
    daily = _sum_compliance([metrics.checklist_stats(db, w, now, not_frequency="weekly", hidden=no_templates) for w in today_wins])
    weekly = _sum_compliance([metrics.checklist_stats(db, w, now, frequency="weekly", hidden=no_templates) for w in week_wins])
    skipped_tasks = select(ChecklistTask.id).where(ChecklistTask.template_id.in_(no_templates or {0}))
    not_mine_t, not_mine_p = approvers.not_mine_templates(db, user), approvers.not_mine_points(db, user)  # waiting for approval counts only what this person may decide
    awaiting_skipped = select(ChecklistTask.id).where(ChecklistTask.template_id.in_((no_templates | not_mine_t) or {0}))
    overdue_stmt = select(func.count()).select_from(ChecklistInstance).where(
        ChecklistInstance.status.in_(OPEN + ("overdue",)), ChecklistInstance.due_at < overdue_after(db, now),
        ChecklistInstance.task_id.not_in(skipped_tasks))
    if location_id is not None:
        overdue_stmt = overdue_stmt.where(ChecklistInstance.location_id == location_id)
    elif scope is not None:
        overdue_stmt = overdue_stmt.where(ChecklistInstance.location_id.in_(scope))
    def scoped(stmt, column):
        if location_id is not None:
            return stmt.where(column == location_id)
        return stmt.where(column.in_(scope)) if scope is not None else stmt

    awaiting_tasks = db.scalar(scoped(select(func.count()).select_from(ChecklistInstance).where(
        ChecklistInstance.status == "pending_verification", ChecklistInstance.task_id.not_in(awaiting_skipped)), ChecklistInstance.location_id))
    awaiting_readings = db.scalar(scoped(select(func.count()).select_from(TemperatureReading).where(
        TemperatureReading.reviewed_at.is_(None), TemperatureReading.rejected_at.is_(None), TemperatureReading.retest_of_id.is_(None), ready_for_approval(),
        TemperatureReading.recorded_at >= now - timedelta(days=14), TemperatureReading.equipment_id.not_in((no_points | not_mine_p) or {0})), TemperatureReading.location_id))
    awaiting_breakage = db.scalar(scoped(select(func.count()).select_from(BreakageIncident).where(
        BreakageIncident.status.in_(("reported", "pending_approval"))), BreakageIncident.location_id))
    temp_today = [metrics.monitoring_stats(db, w, now, hidden=no_points) for w in today_wins]
    stock = metrics.stock_snapshot(db, scope, location_id)
    month_wins = metrics.windows_by(db, now, scope, location_id, lambda t: (t.replace(day=1), t))
    kpis = {
        "scheduled_today": scheduled, "checked_in": present, "not_checked_in": scheduled - present,
        "not_checked_in_people": [{"name": r["name"], "shift": r["shift"], "location": w.loc.name, "started": r["status"] == "absent", "marked_absent": bool(r["recorded"])}
                                  for a, w in zip(attendance, today_wins) for r in a["rows"] if r["day"] == w.today and r["status"] in ("absent", "not_yet_due")],
        "off_today": sum(a["week_off"] + a["on_leave"] for a in attendance),
        "absent": sum(a["absent"] for a in attendance), "on_duty": db.scalar(on_duty_stmt),
        "daily_completion": _percent_block(daily), "weekly_completion": _percent_block(weekly),
        "overdue_tasks": db.scalar(overdue_stmt),
        "awaiting_approval": {"tasks": awaiting_tasks, "readings": awaiting_readings, "breakage": awaiting_breakage},
        "monitoring_checks": {"done": sum(t["done"] for t in temp_today), "due": sum(t["due"] for t in temp_today)},
        "failed_checks": sum(t["failed"] for t in temp_today),
        "equipment_attention": _equipment_attention(db, scope, location_id, now, no_points),
        "capa": _capa_counts(db, scoped, now),
        "inventory": stock["total"],
        "low_stock_items": len(stock["low"]),
        "breakage_today": len(metrics.breakage_in(db, today_wins)), "breakage_month": len(metrics.breakage_in(db, month_wins)),
    }

    trend: dict[date, Counter] = defaultdict(Counter)
    att_trend: dict[date, dict] = defaultdict(lambda: {k: 0 for k in metrics.ATTENDANCE_KEYS})
    for w in range_wins:
        for day, counts in metrics.checklist_stats(db, w, now, employee_id=employee_id, hidden=no_templates)["per_day"].items():
            trend[day].update(counts)
        for day, vals in metrics.attendance_stats(db, w, now, employee_id)["per_day"].items():
            for key, v in vals.items():
                att_trend[day][key] += v
    task_trend = []
    for day in metrics.daterange(d_from, d_to):
        c = trend.get(day, Counter())
        comp = metrics.compliance(c)
        entry = {"date": day.isoformat(), "done": comp["numerator"], "due": comp["denominator"], "percent": comp["percent"],
                 "overdue": c["overdue"], "failed": c["failed"]}
        if task_status:
            entry["selected"] = c[task_status]
        task_trend.append(entry)

    temp_range = [metrics.monitoring_stats(db, w, now, equipment_id, no_points) for w in range_wins]
    movement: dict[date, dict] = defaultdict(lambda: {"in": 0, "out": 0})
    for move in metrics.movements(db, range_wins):
        if move.txn_type in ("receipt", "return", "receipt_void"):
            movement[move.day]["in"] += move.qty_delta  # a voided invoice takes its own delivery back out
        elif move.txn_type in ("issue", "breakage", "damage"):
            movement[move.day]["out"] += -move.qty_delta

    months = _breakage_by_month(db, scope, location_id, now)
    return {
        "role": user.role.name, "kpis": kpis,
        "charts": {
            "task_trend": task_trend,
            "weekly_compliance": [{"location": w.loc.name, **_percent_block(metrics.checklist_stats(db, w, now, frequency="weekly", hidden=no_templates))}
                                  for w in week_wins],
            "monitoring_compliance": [{k: e[k] for k in ("equipment", "location", "due", "done", "failed")}
                                       | {"percent": metrics.pct(e["done"], e["due"])}
                                       for t in temp_range for e in t["equipment"].values()],
            "breakage_trend": months,
            "inventory_movement": [{"date": d.isoformat(), **movement.get(d, {"in": 0, "out": 0})}
                                   for d in metrics.daterange(d_from, d_to)],
            "attendance_trend": [{"date": d.isoformat(), **att_trend.get(d, {k: 0 for k in metrics.ATTENDANCE_KEYS})}
                                 for d in metrics.daterange(d_from, d_to) if d <= first],
        },
        "filters": {"date_from": d_from.isoformat(), "date_to": d_to.isoformat(), "location_id": location_id},
    }


def _breakage_by_month(db: Session, scope: set[int] | None, location_id: int | None, now: datetime) -> list[dict]:
    tzs = {loc.id: loc.timezone for loc in db.scalars(select(Location))}
    stmt = select(BreakageIncident).where(BreakageIncident.status != "rejected",
                                          BreakageIncident.occurred_at >= now - timedelta(days=190))
    if location_id is not None:
        stmt = stmt.where(BreakageIncident.location_id == location_id)
    elif scope is not None:
        stmt = stmt.where(BreakageIncident.location_id.in_(scope))
    buckets: dict[str, dict] = {}
    cursor = now.replace(day=1)
    for _ in range(6):
        buckets[cursor.strftime("%Y-%m")] = {"incidents": 0, "qty": 0, "est_cost": 0.0}
        cursor = (cursor - timedelta(days=1)).replace(day=1)
    for inc in db.scalars(stmt):
        key = timeutil.to_local(inc.occurred_at, tzs[inc.location_id]).strftime("%Y-%m")
        if key in buckets:
            buckets[key]["incidents"] += 1
            buckets[key]["qty"] += inc.qty
            buckets[key]["est_cost"] += float(inc.est_cost or 0)
    return [{"month": k, **v} for k, v in sorted(buckets.items())]


SECTION_PERMISSION = {"people": "attendance.view", "checklists": "checklist.view", "monitoring": "temp.view",
                      "stock": "inventory.module", "breakage": "breakage.view"}
APPROVAL_PERMISSION = {"tasks": "checklist.verify", "readings": "temp.review", "breakage": "breakage.review"}
CATEGORY_SECTION = {"verification": "checklists", "overdue_task": "checklists", "monitoring_check": "monitoring",
                    "corrective_action": "monitoring", "monitoring_review": "monitoring", "breakage": "breakage",
                    "transfer": "stock", "attendance": "people", "low_stock": "stock"}


DASHBOARD_PARTS = {"people": "Staff and attendance", "checklists": "Checklists and tasks", "monitoring": "Monitoring and food safety",
                   "stock": "Stock and transfers", "breakage": "Breakage", "approvals": "Waiting for approval"}


def _sections(allowed: set[str], chosen: list[str] | None = None) -> list[str]:
    """The parts of the dashboard a role may open, narrowed to the ones its manager chose (all of them when nothing was chosen)."""
    return [s for s, p in SECTION_PERMISSION.items() if p in allowed and (chosen is None or s in chosen)]


def _limit_to_permissions(view: dict, allowed: set[str], chosen: list[str] | None = None) -> dict:
    """Blanks every part of the dashboard the role may not open, and lists what is left for the page to show."""
    shown = _sections(allowed, chosen)
    k, charts, empty = view["kpis"], view["charts"], {"numerator": 0, "denominator": 0, "percent": None}
    if "people" not in shown:
        k.update(scheduled_today=0, checked_in=0, not_checked_in=0, not_checked_in_people=[], off_today=0, absent=0, on_duty=0)
        charts["attendance_trend"] = []
    if "checklists" not in shown:
        k.update(daily_completion=empty, weekly_completion=empty, overdue_tasks=0)
        charts["task_trend"], charts["weekly_compliance"] = [], []
    if "monitoring" not in shown:
        k.update(monitoring_checks={"done": 0, "due": 0}, failed_checks=0, equipment_attention=0)
        charts["monitoring_compliance"] = []
    if "stock" not in shown:
        k.update(inventory={"qty": 0, "value": 0.0}, low_stock_items=0)
        charts["inventory_movement"] = []
    if "breakage" not in shown:
        k.update(breakage_today=0, breakage_month=0)
        charts["breakage_trend"] = []
    approvals = [a for a, p in APPROVAL_PERMISSION.items() if p in allowed and (chosen is None or "approvals" in chosen)]
    for kind in APPROVAL_PERMISSION.keys() - set(approvals):
        k["awaiting_approval"][kind] = 0
    return {**view, "sections": shown, "approvals": approvals}


def _supervisor_extras(db: Session, user: User, now: datetime, location_id: int | None, allowed: set[str], chosen: list[str] | None = None) -> dict:
    scope = scoped_locations(user, db)
    ids = {location_id} if location_id is not None else scope
    shown = _sections(allowed, chosen)
    items = [i for i in pending_items(db, ids, now, hidden_templates(db, user), user) if CATEGORY_SECTION.get(i["category"]) in shown]
    transfers = select(func.count()).select_from(InventoryTransfer).where(InventoryTransfer.status == "requested")
    if ids is not None:
        transfers = transfers.where(InventoryTransfer.from_location_id.in_(ids))
    today_wins = metrics.windows_by(db, now, scope, location_id, lambda t: (t, t))
    staff = [r for w in today_wins for r in metrics.attendance_stats(db, w, now)["rows"]] if "people" in shown else []
    return {
        "pending": {**grouped(items), "items": items[:25]},
        "staff_today": [{"name": r["name"], "shift": r["shift"], "status": r["status"], "late_minutes": r["late_minutes"]} for r in staff],
        "stock_requests": db.scalar(transfers) if "stock" in shown else 0,
        "to_verify": sum(1 for i in items if i["category"] == "verification"),
        "failed_readings_open": sum(1 for i in items if i["category"] == "corrective_action"),
    }


def _my_locations(db: Session, user: User) -> set[int]:
    """Where this person works; someone tied to no outlet works at every location."""
    scope = scoped_locations(user, db)
    return set(db.scalars(select(Location.id))) if scope is None else scope


def _my_instances(db: Session, user: User, loc: Location, now: datetime, hidden: set[int]):
    """Today's checklist tasks at one location that are this person's: given to them, or to nobody with a role they hold."""
    emp = user.employee
    return db.execute(select(ChecklistInstance, ChecklistTask).join(ChecklistTask, ChecklistTask.id == ChecklistInstance.task_id)
                      .where(ChecklistInstance.location_id == loc.id, ChecklistInstance.local_date == timeutil.local_date(now, loc.timezone),
                             or_(ChecklistInstance.assigned_employee_id == (emp.id if emp else -1),
                                 and_(ChecklistInstance.assigned_employee_id.is_(None),
                                      or_(ChecklistTask.assigned_role.is_(None), ChecklistTask.assigned_role.in_(role_names(user))))))
                      .where(ChecklistTask.template_id.not_in(hidden or {0}))
                      .order_by(ChecklistInstance.due_at)).all()


def _steward_view(db: Session, user: User, now: datetime, chosen: list[str] | None = None) -> dict:
    emp = user.employee
    scope = _my_locations(db, user)
    open_rec = db.scalar(select(AttendanceRecord).where(AttendanceRecord.employee_id == emp.id,
                                                        AttendanceRecord.open_flag == 1)) if emp else None
    tasks: Counter = Counter()
    task_rows = []
    hidden = hidden_templates(db, user)  # checklists this role does not see are left out of its counts too
    for loc in db.scalars(select(Location).where(Location.id.in_(scope), Location.active.is_(True))):
        rows = _my_instances(db, user, loc, now, hidden)
        for inst, task in rows:
            state = effective_status(inst, overdue_after(db, now))
            tasks[state] += 1
            if state not in ("completed", "verified", "waived", "pending_verification"):
                task_rows.append({"id": inst.id, "description": task.description, "status": state,
                                  "due_at": inst.due_at.isoformat() + "Z" if inst.due_at else None})
    equipment = [eq for eq in db.scalars(select(Equipment).where(Equipment.location_id.in_(scope), Equipment.active.is_(True))) if may_record(user, eq)]
    checks = due_checks(db, equipment, now)
    issues = db.scalar(select(func.count()).select_from(CorrectiveAction).join(
        TemperatureReading, TemperatureReading.id == CorrectiveAction.reading_id).where(
        TemperatureReading.location_id.in_(scope), CorrectiveAction.status.not_in(CLOSED_ACTIONS)))
    total = sum(tasks.values())
    done = tasks["completed"] + tasks["verified"] + tasks["pending_verification"]
    sections = [p for p in ("checklists", "monitoring") if chosen is None or p in chosen]  # a steward's dashboard has these two parts
    if "checklists" not in sections:
        tasks, task_rows, total, done = Counter(), [], 0, 0
    if "monitoring" not in sections:
        checks, issues = [], 0
    return {
        "sections": sections,
        "role": STEWARD, "checked_in": open_rec is not None,
        "check_in_at": open_rec.check_in_at.isoformat() + "Z" if open_rec else None,
        "tasks": {"total": total, "done": done, "overdue": tasks["overdue"], "outstanding": task_rows[:20]},
        "monitoring_checks": {"due": sum(1 for c in checks if c["status"] == "due"),
                               "overdue": sum(1 for c in checks if c["status"] == "overdue")},
        "unresolved_issues": issues,
    }


@router.get("")
def dashboard(location_id: int | None = None, date_from: date | None = None, date_to: date | None = None,
              employee_id: int | None = None, equipment_id: int | None = None,
              task_status: str | None = None, user: User = Depends(require("dashboard.view")),
              db: Session = Depends(get_db)):
    now = timeutil.utc_now()
    if location_id is not None:
        check_location(user, db, location_id)
    chosen = None if user.role.tier == "manager" else user.role.dashboard
    if user.role.tier == STEWARD:
        return _steward_view(db, user, now, chosen)
    try:
        view = _manager_view(db, user, now, location_id, date_from, date_to, employee_id, equipment_id, task_status)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    allowed = permissions_of(user)
    if user.role.tier != "manager":
        view["supervisor"] = _supervisor_extras(db, user, now, location_id, allowed, chosen)
    return _limit_to_permissions(view, allowed, chosen)


COMPLIANCE_DEFAULT_DAYS = 7


@router.get("/compliance")
def compliance_view(location_id: int | None = None, days: int = Query(COMPLIANCE_DEFAULT_DAYS, ge=1, le=DASHBOARD_DAYS),
                    date_from: date | None = None, date_to: date | None = None, user: User = Depends(require("dashboard.view")), db: Session = Depends(get_db)):
    """How each outlet in the user's scope kept up over the period (`days`, default the last 7): on-time work, failed readings, what is open now."""
    if user.role.tier == STEWARD:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The compliance view is for managers and supervisors")
    now = timeutil.utc_now()
    if location_id is not None:
        check_location(user, db, location_id)
    scope = scoped_locations(user, db)
    shown = _sections(permissions_of(user), None if user.role.tier == "manager" else user.role.dashboard)
    try:
        first = metrics.windows_by(db, now, scope, location_id, lambda t: (t, t))
        end = date_to or (first[0].today if first else timeutil.local_date(now, "UTC"))
        start = date_from or end - timedelta(days=days - 1)
        if (end - start).days >= DASHBOARD_DAYS:
            raise ValueError(f"The compliance view covers at most {DASHBOARD_DAYS} days; use the reports for longer periods")
        wins = metrics.windows(db, now, scope, location_id, start, end)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    outlets = compliance.outlet_compliance(db, wins, now, hidden_templates(db, user), hidden_points(db, user),
                                           checklists="checklists" in shown, monitoring="monitoring" in shown)
    return {"range": {"date_from": start.isoformat(), "date_to": end.isoformat()}, "sections": [p for p in shown if p in ("checklists", "monitoring")],
            "outlets": outlets}


SOON_MINUTES = 30  # a task or check due within this long reads "Due now"


def _chip(due: datetime | None, now: datetime, late: bool) -> str:
    if late:
        return "overdue"
    return "due_now" if due and due <= now + timedelta(minutes=SOON_MINUTES) else "due_soon"


@router.get("/my-work")
def my_work(user: User = Depends(require("dashboard.view")), db: Session = Depends(get_db)):
    """One list of what is due or overdue for this person: their checklist tasks, the monitoring checks they may record and, if they
    record readings, probes needing a calibration check. `next` is the earliest check that has not opened yet, for the empty state."""
    now = timeutil.utc_now()
    chosen = None if user.role.tier == "manager" else user.role.dashboard
    wants = lambda part: chosen is None or part in chosen  # noqa: E731
    scope = _my_locations(db, user)
    locations = {loc.id: loc for loc in db.scalars(select(Location).where(Location.id.in_(scope), Location.active.is_(True)))}
    iso = lambda d: d.isoformat() + "Z" if d else None  # noqa: E731
    items: list[dict] = []
    next_up: dict | None = None
    if wants("checklists"):
        hidden, late_after = hidden_templates(db, user), overdue_after(db, now)
        for loc in locations.values():
            for inst, task in _my_instances(db, user, loc, now, hidden):
                if inst.status not in OPEN:
                    continue  # finished, waiting for a supervisor, or waived: nothing left for this person to do
                late = effective_status(inst, late_after) == "overdue"
                items.append({"kind": "task", "key": f"task-{inst.id}", "title": task.description, "location_id": loc.id, "location": loc.name,
                              "due_at": iso(inst.due_at), "state": _chip(inst.due_at, now, late),
                              "late_minutes": max(1, int((now - inst.due_at).total_seconds() // 60)) if late and inst.due_at else None})
    if wants("monitoring"):
        equipment = [eq for eq in db.scalars(select(Equipment).where(Equipment.location_id.in_(locations), Equipment.active.is_(True))) if may_record(user, eq)]
        merged: dict[tuple, dict] = {}  # stages of one point due at the same time are one job, as on the monitoring page
        for c in due_checks(db, equipment, now):
            if c["status"] == "done":
                continue
            if c["status"] == "upcoming" and not c["open"]:
                if next_up is None or c["slot_at"] < next_up["due_at"]:
                    next_up = {"title": f"{c['equipment']} ({c['stage'].replace('_', ' ')})", "due_at": c["slot_at"], "location_id": c["location_id"]}
                continue
            key = (c["equipment_id"], c["slot_at"])
            if key in merged:
                merged[key]["title"] += f" and {c['stage'].replace('_', ' ')}"
                continue
            slot = datetime.fromisoformat(c["slot_at"].rstrip("Z"))
            merged[key] = {"kind": "check", "key": f"check-{c['equipment_id']}-{c['slot_at']}", "title": f"{c['equipment']}: {c['stage'].replace('_', ' ')}",
                           "location_id": c["location_id"], "location": locations[c["location_id"]].name, "due_at": c["slot_at"],
                           "state": _chip(slot, now, c["status"] == "overdue"), "equipment_id": c["equipment_id"], "late_minutes": None}
        items += merged.values()
    if "temp.record" in permissions_of(user):
        for probe in db.scalars(select(Probe).where(Probe.location_id.in_(locations), Probe.active.is_(True)).order_by(Probe.code)):
            st = calibration.status_of(db, probe, now)
            if st["status"] == "ok":
                continue
            late = st["status"] in ("never", "failed", "overdue")
            items.append({"kind": "calibration", "key": f"probe-{probe.id}", "title": f"Check probe {probe.name} ({probe.code})",
                          "location_id": probe.location_id, "location": locations[probe.location_id].name,
                          "due_at": iso(st["due_at"]) if st["status"] in ("overdue", "due_soon") else None,  # a failed or never-checked probe is due now, whatever its next date says
                          "state": "overdue" if late else "due_soon", "late_minutes": None,
                          "note": {"never": "Never checked", "failed": "Failed its last check"}.get(st["status"])})
    # overdue first, then by due time (a probe never checked has no time and goes to the top of the overdue ones)
    items.sort(key=lambda i: (i["state"] != "overdue", i["due_at"] or ""))
    return {"items": items, "next": next_up}
