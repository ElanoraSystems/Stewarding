from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..text import plural
from .. import timeutil
from ..models import (AttendanceRecord, BreakageIncident, ChecklistInstance, ChecklistTask, CorrectiveAction, Employee,
                      Equipment, InventoryTransfer, Location, Shift, TemperatureReading)
from . import approvers
from .checklists import OPEN, overdue_after
from .visibility import hidden_points
from .inventory import shortage_rows
from .settings import get_setting
from .monitoring import CLOSED_ACTIONS, describe, due_checks, may_record, ready_for_approval
from .reference import employee_names, user_names

URGENCY_RANK = {"critical": 0, "high": 1, "normal": 2}


PENDING_DAYS = 30  # older overdue tasks are history, not pending work


def checkout_overdue(db: Session, rec: AttendanceRecord, now: datetime) -> bool:
    """Whether an open check-in is overdue for checking out: after its shift ended (plus a grace), or, with no shift, a long time after checking in."""
    shift = db.get(Shift, rec.shift_id) if rec.shift_id else None
    if shift:
        ends = timeutil.shift_end_utc(rec.local_date, shift.start_time, shift.end_time, db.get(Location, rec.location_id).timezone)
        return now > max(ends, rec.check_in_at) + timedelta(hours=get_setting(db, "attendance.missed_checkout_after_shift_hours"))
    return now - rec.check_in_at > timedelta(hours=max(get_setting(db, "attendance.missed_checkout_hours"), _longest_shift_hours(db)))


def _longest_shift_hours(db: Session) -> float:
    """With no shift on the record the person could be on any of them, so wait for the longest shift plus the usual grace before calling a check-out missed."""
    longest = max((timeutil.shift_minutes(s.start_time, s.end_time) for s in db.scalars(select(Shift).where(Shift.active.is_(True), Shift.kind == "work"))), default=0)
    return longest / 60 + get_setting(db, "attendance.missed_checkout_after_shift_hours") if longest else 0


def _minutes(now: datetime, since: datetime | None) -> int:
    return max(0, int((now - since).total_seconds() // 60)) if since else 0


def pending_items(db: Session, location_ids: set[int] | None, now: datetime, hidden: set[int] | None = None, viewer=None) -> list[dict]:
    """Everything outstanding right now, with location, urgency, responsible person and overdue minutes."""
    locations = {loc.id: loc.name for loc in db.scalars(select(Location)) if location_ids is None or loc.id in location_ids}
    names, by_user = employee_names(db), user_names(db)
    items: list[dict] = []

    def add(category, loc_id, urgency, responsible, description, since, link):
        items.append({"category": category, "location_id": loc_id, "location": locations[loc_id], "urgency": urgency,
                      "responsible": responsible, "description": description,
                      "overdue_minutes": _minutes(now, since), "link": link})

    not_mine_t = approvers.not_mine_templates(db, viewer) if viewer is not None else set()  # what someone else is named to approve is not this person's to wait on
    not_mine_p = (approvers.not_mine_points(db, viewer) | hidden_points(db, viewer)) if viewer is not None else set()
    since = now - timedelta(days=PENDING_DAYS)
    rows = db.execute(
        select(ChecklistInstance.location_id, ChecklistInstance.status, ChecklistInstance.completed_at, ChecklistInstance.due_at,
               ChecklistInstance.assigned_employee_id, ChecklistTask.description, ChecklistTask.priority, ChecklistTask.assigned_role, ChecklistTask.template_id)
        .join(ChecklistTask, ChecklistTask.id == ChecklistInstance.task_id)
        .where(ChecklistInstance.location_id.in_(locations), ChecklistInstance.due_at >= since,
               ((ChecklistInstance.status.in_(OPEN + ("overdue", "failed"))) & (ChecklistInstance.due_at < overdue_after(db, now)))
               | (ChecklistInstance.status == "pending_verification"))).all()
    for loc_id, state, completed_at, due_at, assignee, description, priority, role, template_id in rows:
        if hidden and template_id in hidden:
            continue  # a checklist this role is not allowed to see
        if state == "pending_verification" and template_id in not_mine_t:
            continue
        if state == "pending_verification":
            add("verification", loc_id, "normal", "Supervisor", f"Verify: {description}", completed_at, "/checklists")
        else:
            urgency = "high" if priority in ("high", "critical") else "normal"
            who = names.get(assignee) or f"Unassigned ({role or 'steward'})"
            add("overdue_task", loc_id, urgency, who, description, due_at, "/checklists")

    equipment = [eq for eq in db.scalars(select(Equipment).where(Equipment.location_id.in_(locations), Equipment.active.is_(True))) if viewer is None or may_record(viewer, eq)]  # a log limited to other job titles is left out
    sup_names = {eq.id: names.get(eq.supervisor_id, "Supervisor") for eq in equipment}
    for check in due_checks(db, equipment, now):
        if check["status"] == "overdue":
            slot = datetime.fromisoformat(check["slot_at"].rstrip("Z"))
            add("monitoring_check", check["location_id"], "critical", sup_names[check["equipment_id"]],
                f"Check overdue: {check['equipment']} ({check['stage']})", slot, "/monitoring")

    for action, reading in db.execute(
            select(CorrectiveAction, TemperatureReading).join(TemperatureReading, TemperatureReading.id == CorrectiveAction.reading_id)
            .where(TemperatureReading.location_id.in_(locations), CorrectiveAction.status.not_in(CLOSED_ACTIONS))).all():
        add("corrective_action", reading.location_id, "critical", by_user.get(action.taken_by, "Supervisor"),
            f"Failed reading {describe(reading)} ({reading.stage}) - {action.status.replace('_', ' ')}",
            reading.recorded_at, "/monitoring")

    cutoff = now - timedelta(days=14)
    for loc_id, count, oldest in db.execute(
            select(TemperatureReading.location_id, func.count(), func.min(TemperatureReading.recorded_at))
            .join(Equipment, Equipment.id == TemperatureReading.equipment_id)
            .where(Equipment.active.is_(True), TemperatureReading.location_id.in_(locations), TemperatureReading.reviewed_at.is_(None), TemperatureReading.rejected_at.is_(None), ready_for_approval(),
                   TemperatureReading.retest_of_id.is_(None), TemperatureReading.recorded_at >= cutoff, Equipment.id.not_in(not_mine_p or {0}))
            .group_by(TemperatureReading.location_id)):
        add("monitoring_review", loc_id, "normal", "Supervisor or manager", f"{plural(count, 'monitoring reading')} awaiting approval",
            oldest, "/monitoring")

    for incident in db.scalars(select(BreakageIncident).where(
            BreakageIncident.location_id.in_(locations), BreakageIncident.status.in_(("reported", "pending_approval")))):
        add("breakage", incident.location_id, "high", "Manager" if incident.status == "pending_approval" else "Supervisor",
            f"{incident.code} {incident.status.replace('_', ' ')}", incident.occurred_at, "/breakage")

    for transfer in db.scalars(select(InventoryTransfer).where(InventoryTransfer.status == "requested",
                                                               InventoryTransfer.from_location_id.in_(locations))):
        add("transfer", transfer.from_location_id, "normal", "Manager", f"Transfer #{transfer.id} awaiting approval",
            transfer.requested_at, "/stock-movements")

    for rec in db.scalars(select(AttendanceRecord).where(AttendanceRecord.location_id.in_(locations),
                                                         AttendanceRecord.open_flag == 1)):
        if checkout_overdue(db, rec, now):
            add("attendance", rec.location_id, "high", names.get(rec.employee_id, "Employee"), "Missed check-out",
                rec.check_in_at, "/attendance")

    for balance, item, minimum in shortage_rows(db, set(locations)):
        add("low_stock", balance.location_id, "normal", "Supervisor",
            f"Low stock: {item.name} ({balance.qty} of minimum {minimum})", None, "/inventory")

    return sorted(items, key=lambda i: (URGENCY_RANK[i["urgency"]], i["location"], -i["overdue_minutes"]))


def grouped(items: list[dict]) -> dict:
    by_location: dict[str, dict[str, int]] = {}
    for item in items:
        bucket = by_location.setdefault(item["location"], {"critical": 0, "high": 0, "normal": 0})
        bucket[item["urgency"]] += 1
    return {"total": len(items), "by_location": by_location,
            "by_urgency": {u: sum(1 for i in items if i["urgency"] == u) for u in URGENCY_RANK}}
