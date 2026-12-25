from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..text import plural
from .. import timeutil
from ..models import (AbsenceRecord, AttendanceRecord, ChecklistInstance, ChecklistTask, ChecklistTemplate, CorrectiveAction, Employee, Equipment,
                      CountRound, EquipmentSchedule, Location, Notification, Probe, RoundCount, Role, Shift, ShiftAssignment, TemperatureReading, User)
from ..permissions import MANAGER, STEWARD, SUPERVISOR
from . import summary
from .checklists import OPEN, alerts_for, is_closed, overdue_after
from .inventory import shortage_rows
from . import approvers, calibration, capa, documents, hygiene
from .notify import notify, recipients
from .settings import get_setting
from .visibility import norm_title
from .monitoring import LEVEL_LABEL, describe, due_checks, pending_entries

SUMMARY_HOUR = time(8, 0)


def _hm(utc: datetime, tz: str) -> str:
    return timeutil.to_local(utc, tz).strftime("%H:%M")


def missing_checkins(db: Session, location: Location, now: datetime) -> int:
    """Scheduled staff who have not checked in once their shift start plus grace has passed."""
    tz = location.timezone
    day = timeutil.local_date(now, tz)
    if is_closed(db, location.id, day):
        return 0
    rows = db.execute(
        select(ShiftAssignment, Employee, Shift).join(Employee, Employee.id == ShiftAssignment.employee_id)
        .join(Shift, Shift.id == ShiftAssignment.shift_id)
        .where(ShiftAssignment.location_id == location.id, ShiftAssignment.weekday == day.weekday(),
               Employee.status == "active", Shift.active.is_(True),
               Shift.kind == "work")).all()
    away = set(db.scalars(select(AbsenceRecord.employee_id).where(
        AbsenceRecord.local_date == day, AbsenceRecord.voided_at.is_(None))))
    created = 0
    for assignment, emp, shift in rows:
        if not assignment.applies_on(day):
            continue
        start = timeutil.local_to_utc(day, shift.start_time, tz)
        end = timeutil.shift_end_utc(day, shift.start_time, shift.end_time, tz)
        if not (start + timedelta(minutes=shift.grace_minutes) < now < end):
            continue
        if emp.id in away or db.scalar(select(AttendanceRecord.id).where(AttendanceRecord.employee_id == emp.id,
                                                                         AttendanceRecord.local_date == day)):
            continue
        targets = recipients(db, location.id, SUPERVISOR, MANAGER, category="attendance") + ([emp.user_id] if emp.user_id else [])
        created += notify(db, targets, "no_checkin", f"{emp.full_name} has not checked in ({shift.name} started {_hm(start, tz)})",
                          key=f"nocheckin:{emp.id}:{day}:{shift.id}", priority="high", location_id=location.id,
                          link="/attendance")
    return created


def missed_checkouts(db: Session, now: datetime) -> int:
    """Someone still checked in well after their shift should have ended (or, with no shift, a long time after checking in)."""
    created = 0
    for rec in db.scalars(select(AttendanceRecord).where(AttendanceRecord.open_flag == 1)):
        if not summary.checkout_overdue(db, rec, now):
            continue  # a night shift is not over until the morning
        emp = db.get(Employee, rec.employee_id)
        targets = recipients(db, rec.location_id, SUPERVISOR, MANAGER, category="attendance") + ([emp.user_id] if emp.user_id else [])
        created += notify(db, targets, "missed_checkout", f"{emp.full_name} has not checked out", key=f"missedout:{rec.id}",
                          priority="high", location_id=rec.location_id, link="/attendance")
    return created


def checklist_alerts(db: Session, location: Location, now: datetime) -> int:
    """Reminders before a deadline, an alert when it passes, then escalation to supervisor and manager."""
    lead = timedelta(minutes=get_setting(db, "reminder.lead_minutes"))
    to_supervisor = timedelta(minutes=get_setting(db, "escalation.supervisor_after_minutes"))
    to_manager = timedelta(minutes=get_setting(db, "escalation.manager_after_minutes"))
    tz = location.timezone
    rows = db.execute(
        select(ChecklistInstance, ChecklistTask, ChecklistTemplate).join(ChecklistTask, ChecklistTask.id == ChecklistInstance.task_id)
        .join(ChecklistTemplate, ChecklistTemplate.id == ChecklistTask.template_id)
        .where(ChecklistInstance.location_id == location.id, ChecklistInstance.status.in_(OPEN + ("overdue",)),
               ChecklistInstance.due_at.is_not(None), ChecklistTask.active.is_(True),
               ChecklistTemplate.active.is_(True))).all()  # a task or checklist turned off sends nothing, even for work already created today
    groups: dict[tuple[datetime, tuple[str, ...]], list[tuple[ChecklistInstance, ChecklistTask]]] = {}
    if is_closed(db, location.id, timeutil.local_date(now, tz)):
        return 0  # the place is closed today, so nothing is expected
    grace = now - overdue_after(db, now)
    for inst, task, template in rows:
        if alerts_for(db, task.priority):  # tasks below the chosen priority still show on screen, they just do not alert
            # a checklist limited to certain job titles is alerted on its own, so only those hear about it
            groups.setdefault((inst.due_at, tuple(sorted(template.visible_to or ()))), []).append((inst, task))
    title_of_user = {u: norm_title(t) for u, t in db.execute(select(Employee.user_id, Employee.job_title).where(Employee.user_id.is_not(None))).all()} if any(a for _, a in groups) else {}
    created = 0
    for (due, audience), members in groups.items():
        stamp, label = due.strftime("%Y%m%d%H%M"), _hm(due, tz)
        suffix = f":{'-'.join(audience)}" if audience else ""  # unrestricted checklists keep their original keys
        count = len(members)

        def only_audience(user_ids: list[int]) -> list[int]:
            return [u for u in user_ids if title_of_user.get(u) in {norm_title(t) for t in audience}] if audience else user_ids

        crew = only_audience(recipients(db, location.id, STEWARD, SUPERVISOR, category="checklists"))
        if due - lead <= now < due:
            created += notify(db, crew, "task_due_soon", f"{plural(count, 'task')} due at {label} - {location.name}",
                              key=f"approach:{location.id}:{stamp}{suffix}", location_id=location.id, due_at=due, link="/checklists")
        if now >= due + grace:
            late = now - due
            created += notify(db, crew, "task_overdue", f"{plural(count, 'task')} overdue since {label} - {location.name}",
                              key=f"overdue:{location.id}:{stamp}{suffix}", priority="high", location_id=location.id,
                              due_at=due, link="/checklists")
            if late >= to_supervisor:
                created += notify(db, only_audience(recipients(db, location.id, SUPERVISOR, category="checklists")), "task_escalated",
                                  f"Escalation: {plural(count, 'task')} still open since {label} - {location.name}",
                                  key=f"esc_sup:{location.id}:{stamp}{suffix}", priority="high", location_id=location.id,
                                  due_at=due, link="/checklists")
            if late >= to_manager:
                created += notify(db, recipients(db, None, MANAGER, category="checklists"), "task_escalated",
                                  f"Escalation to manager: {plural(count, 'task')} open since {label} - {location.name}",
                                  key=f"esc_mgr:{location.id}:{stamp}{suffix}", priority="critical", location_id=location.id,
                                  due_at=due, link="/checklists", requires_ack=True)
        mine: dict[int, list[tuple[ChecklistInstance, ChecklistTask]]] = {}
        for inst, task in members:
            if now >= due + grace and inst.assigned_employee_id:
                mine.setdefault(inst.assigned_employee_id, []).append((inst, task))
        for employee_id, theirs in mine.items():  # a person hears once about what is overdue for them at one time, not once for every task
            emp = db.get(Employee, employee_id)
            if emp and emp.user_id:
                if len(theirs) == 1:
                    inst, task = theirs[0]
                    created += notify(db, [emp.user_id], "task_overdue", f"Your task is overdue: {task.description}",
                                      key=f"taskover:{inst.id}", priority="high", location_id=location.id, due_at=due, link="/checklists")
                else:
                    created += notify(db, [emp.user_id], "task_overdue", f"{len(theirs)} of your tasks are overdue since {label}",
                                      body="\n".join(task.description for _, task in theirs[:40]), key=f"taskover:{location.id}:{stamp}:{employee_id}:{len(theirs)}",
                                      priority="high", location_id=location.id, due_at=due, link="/checklists")
        reached: dict[int, list[ChecklistTask]] = {}
        for inst, task in members:
            if task.escalation_minutes is not None and now >= due + timedelta(minutes=task.escalation_minutes):
                reached.setdefault(task.escalation_minutes, []).append((inst, task))
        for minutes, group in reached.items():  # tasks that reach their own escalation time together are one message
            if len(group) == 1:
                inst, task = group[0]
                created += notify(db, recipients(db, location.id, SUPERVISOR, MANAGER, category="checklists"), "task_escalated",
                                  f"Escalation: {task.description}", key=f"esc_task:{inst.id}", priority="high", location_id=location.id, due_at=due, link="/checklists")
            else:
                created += notify(db, recipients(db, location.id, SUPERVISOR, MANAGER, category="checklists"), "task_escalated",
                                  f"Escalation: {len(group)} tasks still open since {label} - {location.name}", body="\n".join(task.description for _, task in group[:40]),
                                  key=f"esc_task:{location.id}:{stamp}:{minutes}:{len(group)}", priority="high", location_id=location.id, due_at=due, link="/checklists")
    return created


def monitoring_alerts(db: Session, location: Location, now: datetime) -> int:
    equipment = list(db.scalars(select(Equipment).where(Equipment.location_id == location.id, Equipment.active.is_(True))))
    created = 0
    checks = due_checks(db, equipment, now)
    roles_of = {eq.id: eq.visible_to for eq in equipment if eq.visible_to}
    names = {u: norm_title(t) for u, t in db.execute(select(Employee.user_id, Employee.job_title).where(Employee.user_id.is_not(None))).all()} if roles_of else {}
    # earlier overdue slots of a schedule are already missed; only the latest one is worth an alert
    latest_overdue = {c["schedule_id"]: c for c in checks if c["status"] == "overdue"}
    for check in checks:
        if check["status"] == "overdue" and latest_overdue[check["schedule_id"]] is not check:
            continue
        slot = check["slot_at"][:16].replace("-", "").replace(":", "").replace("T", "")
        title = f"{check['equipment']} - {check['stage']} check"
        if check["status"] == "due":
            crew = recipients(db, location.id, STEWARD, SUPERVISOR, category="monitoring")
            allowed = roles_of.get(check["equipment_id"])
            if allowed:  # a log limited to certain job titles reminds only those
                crew = [uid for uid in crew if names.get(uid) in {norm_title(t) for t in allowed}]
            created += notify(db, crew, "monitoring_due", f"Check due: {title}",
                              key=f"checkdue:{check['schedule_id']}:{slot}", location_id=location.id, link="/monitoring")
        elif check["status"] == "overdue":
            eq = next((e for e in equipment if e.id == check["equipment_id"]), None)
            who = recipients(db, location.id, SUPERVISOR, MANAGER, category="monitoring")
            level = eq.control_level if eq else "prp"
            label = LEVEL_LABEL.get(level, "")
            created += notify(db, approvers.audience(db, eq, who) if eq else who, "monitoring_overdue",
                              f"{label + ' check' if label else 'Check'} overdue: {title}", key=f"checkover:{check['schedule_id']}:{slot}",
                              priority="critical" if level == "ccp" else "high", location_id=location.id, link="/monitoring")  # a notice only: it closes itself when the check is recorded, so nothing to approve
    return created


def probe_alerts(db: Session, now: datetime) -> int:
    """Tells supervisors and managers which probes are due for a calibration check soon, overdue, or never checked."""
    created = 0
    for probe in db.scalars(select(Probe).where(Probe.active.is_(True))):
        state = calibration.status_of(db, probe, now)
        if state["status"] not in ("due_soon", "overdue", "never"):
            continue
        last = calibration.latest(db, probe.id)
        stamp = last.id if last else 0  # one reminder per check cycle, not one a day
        who = recipients(db, probe.location_id, SUPERVISOR, MANAGER, category="monitoring")
        words = {"due_soon": ("Probe calibration due soon", "normal"), "overdue": ("Probe calibration overdue", "high"), "never": ("Probe never calibrated", "high")}[state["status"]]
        created += notify(db, who, f"probe_{state['status']}", f"{words[0]}: {probe.name} ({probe.code})", key=f"probe_{state['status']}:{probe.id}:{stamp}",
                          priority=words[1], location_id=probe.location_id, link="/calibration")
    return created


def corrective_alerts(db: Session, now: datetime) -> int:
    escalate_after = timedelta(minutes=get_setting(db, "temp.escalate_after_minutes"))
    created = 0
    rows = db.execute(select(CorrectiveAction, TemperatureReading).join(
        TemperatureReading, TemperatureReading.id == CorrectiveAction.reading_id)
        .join(Equipment, Equipment.id == TemperatureReading.equipment_id).join(Location, Location.id == TemperatureReading.location_id)
        .where(CorrectiveAction.status.in_(("action_required", "retest_due", "retest_failed")),
               Equipment.active.is_(True), Location.active.is_(True))).all()  # a point or place that is turned off sends nothing
    for action, reading in rows:
        if action.status == "retest_due" and action.retest_due_at and action.retest_due_at < now:
            point = db.get(Equipment, reading.equipment_id)
            crew = recipients(db, reading.location_id, SUPERVISOR, category="monitoring")
            created += notify(db, (approvers.audience(db, point, crew) if point else crew) + [action.taken_by], "retest_due",
                              f"Retest overdue for {reading.stage}: {describe(reading)}", key=f"retest:{action.id}",
                              priority="critical", location_id=reading.location_id, link="/monitoring", requires_ack=True)
        if now - reading.recorded_at >= escalate_after and action.escalated_at is None:
            action.escalated_at = now
            point = db.get(Equipment, reading.equipment_id)
            managers = recipients(db, None, MANAGER, category="monitoring")
            created += notify(db, approvers.audience(db, point, managers) if point else managers, "monitoring_escalated",
                              f"Unresolved failed check ({describe(reading)}, {reading.stage})",
                              key=f"check_esc:{action.id}", priority="critical", location_id=reading.location_id,
                              link="/monitoring", requires_ack=True)
    return created


def pending_time_outs(db: Session, now: datetime) -> int:
    """Warns that a time out is due: when a time-in entry (defrosting, cooling) has been open as long as its check allows."""
    created = 0
    live = select(Equipment).join(Location, Location.id == Equipment.location_id).where(Equipment.active.is_(True), Location.active.is_(True))  # off means silent
    for entry in pending_entries(db, list(db.scalars(live)), now):
        if entry["limit_minutes"] and entry["minutes_open"] >= entry["limit_minutes"]:
            hours, minutes = divmod(entry["minutes_open"], 60)
            who = recipients(db, entry["location_id"], SUPERVISOR, MANAGER, category="monitoring")
            point = db.get(Equipment, entry["equipment_id"])
            who = approvers.audience(db, point, who) if point else who
            if entry["started_by"] and entry["started_by"] not in who:
                who = [*who, entry["started_by"]]  # the person who started it is told too
            level = point.control_level if point else "prp"
            label = f"{entry['stage']} missed" if entry["stage"] else "Time out due"  # a cooling stage not recorded in time
            created += notify(db, who, "time_out_missing",
                              f"{LEVEL_LABEL[level] + ' ' if level in LEVEL_LABEL else ''}{label}: {entry['item'] or entry['equipment']} ({entry['equipment']}), open {hours} h {minutes:02d} m, limit {entry['limit_minutes'] // 60} h {entry['limit_minutes'] % 60:02d} m",
                              key=f"pending_out:{entry['start_reading_id']}" + (f":{entry['next_schedule_id']}" if entry["stage"] else ""), priority="critical" if level == "ccp" else "high", location_id=entry["location_id"],
                              link="/monitoring", requires_ack=True)
    return created


def low_stock(db: Session, now: datetime) -> int:
    created = 0
    for balance, item, minimum in shortage_rows(db):
        created += notify(db, recipients(db, balance.location_id, SUPERVISOR, MANAGER, category="stock"), "low_stock",
                          f"Low stock: {item.name} ({balance.qty} left, minimum {minimum})",
                          key=f"low:{item.id}:{balance.location_id}:{now.date().isoformat()}", priority="high",
                          location_id=balance.location_id, link="/inventory")
    return created


def daily_summary(db: Session, location: Location, now: datetime) -> int:
    """One pending-activities digest per location per local day, sent after 08:00 local time."""
    tz = location.timezone
    day = timeutil.local_date(now, tz)
    if now < timeutil.local_to_utc(day, SUMMARY_HOUR, tz) or is_closed(db, location.id, day):
        return 0
    items = summary.pending_items(db, {location.id}, now)
    if not items:
        return 0
    counts = summary.grouped(items)["by_urgency"]
    parts = [f"{counts[u]} {label}" for u, label in (("critical", "critical"), ("high", "high priority"), ("normal", "other")) if counts[u]]
    shown = [f"{'!! ' if i['urgency'] == 'critical' else '! ' if i['urgency'] == 'high' else ''}{i['description']} ({i['responsible']})" for i in items[:4]]
    more = len(items) - len(shown)
    body = "\n".join(shown + ([f"and {more} more"] if more > 0 else []))
    return notify(db, recipients(db, location.id, SUPERVISOR, MANAGER, category="summary"), "daily_summary",
                  f"{location.name} - pending: {', '.join(parts)}", body=body,
                  key=f"summary:{location.id}:{day}", location_id=location.id, link="/tasks")


def close_stale_alerts(db: Session, now: datetime) -> int:
    """Closes open alerts whose cause is gone: a check, point or place turned off, or a checkout that has since happened."""
    live_equipment = set(db.scalars(select(Equipment.id).join(Location, Location.id == Equipment.location_id).where(
        Equipment.active.is_(True), Location.active.is_(True))))
    live_schedules = set(db.scalars(select(EquipmentSchedule.id).where(EquipmentSchedule.active.is_(True),
                                                                      EquipmentSchedule.equipment_id.in_(live_equipment or {0}))))
    still_open = set(db.scalars(select(AttendanceRecord.id).where(AttendanceRecord.open_flag == 1)))
    live_tasks = db.execute(
        select(ChecklistInstance.id, ChecklistInstance.location_id, ChecklistInstance.due_at)
        .join(ChecklistTask, ChecklistTask.id == ChecklistInstance.task_id)
        .join(ChecklistTemplate, ChecklistTemplate.id == ChecklistTask.template_id)
        .where(ChecklistInstance.status.in_(OPEN + ("overdue",)), ChecklistTask.active.is_(True), ChecklistTemplate.active.is_(True))).all()
    live_task_ids = {i for i, _, _ in live_tasks}
    live_groups = {f"{loc}:{due:%Y%m%d%H%M}" for _, loc, due in live_tasks if due}
    closed = 0
    for n in db.scalars(select(Notification).where(Notification.resolved_at.is_(None), Notification.kind.in_(
            ("task_due_soon", "task_overdue", "task_escalated")))):
        prefix, _, rest = n.dedupe_key.partition(":")
        if prefix in ("approach", "overdue", "esc_sup", "esc_mgr"):
            gone = ":".join(rest.split(":")[:2]) not in live_groups  # location and time; a limited checklist's key carries its roles after them
        elif prefix in ("taskover", "esc_task") and rest.isdigit():
            gone = int(rest) not in live_task_ids
        else:
            continue
        if gone:  # nothing is open any more (checklist turned off, or the work was done)
            n.resolved_at = now
            n.read_at = n.read_at or now
            closed += 1
    for n in db.scalars(select(Notification).where(Notification.resolved_at.is_(None), Notification.kind.in_(
            ("monitoring_due", "monitoring_overdue", "retest_due", "monitoring_escalated", "time_out_missing", "missed_checkout")))):
        prefix, _, rest = n.dedupe_key.partition(":")
        ident = rest.partition(":")[0]
        if not ident.isdigit():
            continue
        number = int(ident)
        if prefix in ("checkdue", "checkover"):
            gone = number not in live_schedules
        elif prefix in ("retest", "check_esc"):
            equipment_id = db.scalar(select(TemperatureReading.equipment_id).join(CorrectiveAction, CorrectiveAction.reading_id == TemperatureReading.id)
                                     .where(CorrectiveAction.id == number))
            gone = equipment_id not in live_equipment
        elif prefix == "pending_out":
            equipment_id = db.scalar(select(TemperatureReading.equipment_id).where(TemperatureReading.id == number))
            gone = equipment_id not in live_equipment
        elif prefix == "missedout":
            gone = number not in still_open
        else:
            continue
        if gone:
            n.resolved_at = now
            n.read_at = n.read_at or now
            closed += 1
    return closed


def round_reminders(db: Session, now: datetime) -> int:
    """From the deadline of a count round, a daily reminder for every location that has not finished counting."""
    created = 0
    for round_ in db.scalars(select(CountRound).where(CountRound.status == "counting", CountRound.deadline.is_not(None))):
        for rc in db.scalars(select(RoundCount).where(RoundCount.round_id == round_.id, RoundCount.status != "done")):
            place = db.get(Location, rc.location_id)
            today = timeutil.local_date(now, place.timezone)  # the deadline is a date at each place
            if today < round_.deadline:
                continue
            created += notify(db, recipients(db, rc.location_id, SUPERVISOR, MANAGER, category="stock"), "round_overdue",
                              f"Stock count not finished at {place.name} (round '{round_.name}', due {round_.deadline:%d %b})",
                              key=f"roundlate:{round_.id}:{rc.location_id}:{today}", priority="high", location_id=rc.location_id,
                              link="/stock-movements?tab=rounds")
    return created


def run_alerts(db: Session, now: datetime) -> dict[str, int]:
    totals = {"checkins": 0, "checklists": 0, "monitoring": 0, "summary": 0}
    for location in db.scalars(select(Location).where(Location.active.is_(True))):
        totals["checkins"] += missing_checkins(db, location, now)
        totals["checklists"] += checklist_alerts(db, location, now)
        totals["monitoring"] += monitoring_alerts(db, location, now)
        totals["summary"] += daily_summary(db, location, now)
    totals["checkouts"] = missed_checkouts(db, now)
    totals["corrective"] = corrective_alerts(db, now)
    totals["probes"] = probe_alerts(db, now)
    totals["capa"] = capa.overdue_alerts(db, now)
    totals["documents"] = documents.alerts(db, now)
    totals["hygiene"] = hygiene.alerts(db, now)
    totals["low_stock"] = low_stock(db, now)
    totals["closed"] = close_stale_alerts(db, now)
    totals["rounds"] = round_reminders(db, now)
    totals["pending_time_outs"] = pending_time_outs(db, now)
    return totals
