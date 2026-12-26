"""Printable record documents: one titled table per location and monitoring point or checklist, for audits and month end."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .. import timeutil
from ..models import (ApprovalRecord, ChecklistInstance, ChecklistTask, ChecklistTemplate, CorrectiveAction, Employee, Equipment,
                      EquipmentSchedule, FoodItem, InventoryCategory, InventoryItem, Location, Lot, Receipt, ReceiptLine, StockTransaction,
                      Notification, Probe, ProbeCalibration, Supplier, TemperatureReading)
from . import metrics
from .traceability import CONDITIONS, GROUPS
from .receipt_search import apply_search
from .capa import groups as capa_groups
from .hygiene import groups as hygiene_groups
from . import documents
from .cleaning import groups as cleaning_groups
from .pest import groups as pest_groups
from .recall import recall_groups
from .costing import MEASURES, category_rows, cost_report
from .monitoring import LEVEL_LABEL, LEVEL_NAME, describe, missed_checks
from .reference import user_names
from .settings import get_setting

KINDS = {"monitoring": "Monitoring Record", "checklists": "Checklist Record", "checklist_chart": "Checklist Sign-off Sheet",
         "attendance": "Attendance Record", "attendance_sheet": "Employee Attendance Sheet", "receipts": "Receipts and Invoices", "movements": "Stock Issues and Movements",
         "stock_cost": "Stock Cost Report", "stock_cost_category": "Stock Cost by Category", "inventory_detail": "Detailed Inventory Report", "lots": "Lot Register", "approvals": "Approval Decisions", "calibration": "Probe Calibration Record", "recall": "Lot Recall Trace", "capa": "CAPA Register", "cleaning": "Cleaning Schedule and Record", "pest": "Pest Control Log", "allergens": "Allergen Matrix", "certificates": "Certificates and Health Register", "hygiene": "Personal Hygiene Checks"}
STATUS_FILTERS = {"monitoring": ("passed", "failed", "awaiting"),
                  "checklists": ("pending", "completed", "pending_verification", "verified", "failed", "waived"),
                  "attendance": ("present", "late", "absent", "leave", "week_off"),
                  "calibration": ("passed", "failed"), "lots": ("active", "used_up", "discarded", "on_hold"), "receipts": ("posted", "void"), "approvals": ("approved", "rejected"), "capa": ("open", "in_progress", "awaiting_check", "closed", "void")}
MAX_DAYS = 731
CHART_DAYS = 31
MOVEMENTS = {"receipts": ("receipt",), "issues": ("issue",), "returns": ("return",), "transfers": ("transfer_in", "transfer_out"),
             "breakage": ("damage", "breakage"), "adjustments": ("adjustment",), "opening": ("opening",)}


@dataclass
class Filters:
    location_id: int | None = None
    equipment_id: int | None = None
    employee_id: int | None = None
    supplier_id: int | None = None
    item_id: int | None = None
    movement: str | None = None
    frequency: str | None = None
    status: str | None = None
    food_group: str | None = None
    equipment_kind: str | None = None
    template_id: int | None = None
    q: str | None = None  # receipts: words to find on the document
    txn_type: str | None = None  # movements: one exact kind of movement
    date_by: str = "invoice"  # receipts and movements: date deliveries by their invoice date or the day they were received
    layout: str = "auto"  # monitoring: auto puts one visit on one row with a column for each measurement; lines keeps one line per reading


def _limits(reading: TemperatureReading) -> str:
    if reading.value_type == "yes_no":
        return "Must be Yes"
    if reading.value_type in ("text", "choice", "date", "time", "signature", "image"):
        return {"choice": "Choice", "date": "Date", "time": "Time", "signature": "Signature", "image": "Image"}.get(reading.value_type, "Written answer")
    low = "-" if reading.min_limit is None else f"{reading.min_limit.normalize():f}"
    high = "-" if reading.max_limit is None else f"{reading.max_limit.normalize():f}"
    return f"{low} to {high} {reading.unit or ''}".strip()


def _bounds(day_from: date, day_to: date, tz: str) -> tuple[datetime, datetime]:
    return (timeutil.local_to_utc(day_from, time(0, 0), tz), timeutil.local_to_utc(day_to + timedelta(days=1), time(0, 0), tz))


def _names(db: Session) -> dict[int, str]:
    return user_names(db)


def _locations(db: Session, scope: set[int] | None, location_id: int | None) -> list[Location]:
    stmt = select(Location).where(Location.active.is_(True))
    if location_id is not None:
        stmt = stmt.where(Location.id == location_id)
    elif scope is not None:
        stmt = stmt.where(Location.id.in_(scope))
    return list(db.scalars(stmt.order_by(Location.name)))


READING_STATUS = {"passed": lambda r: r.passed, "failed": lambda r: not r.passed, "awaiting": lambda r: not r.reviewed_at and not r.rejected_at}


VISIT_GAP = timedelta(minutes=5)


def _visits(readings: list[TemperatureReading]) -> list[list[TemperatureReading]]:
    """Readings taken in one visit: the same person, within a few minutes, each check once. A repeat of a check (a retest) starts a new visit."""
    visits: list[list[TemperatureReading]] = []
    for r in readings:
        if visits and r.recorded_by == visits[-1][-1].recorded_by and r.recorded_at - visits[-1][-1].recorded_at <= VISIT_GAP \
                and all(x.schedule_id != r.schedule_id for x in visits[-1]):
            visits[-1].append(r)
        else:
            visits.append([r])
    return visits


def _tone(r: TemperatureReading) -> str:
    """How a reading should look in a grid: outside its limit, inside but close to it (the amber zone), or fine."""
    return "bad" if not r.passed else "warn" if getattr(r, "warning", False) else "ok"


def _grid_rows(db: Session, eq: Equipment, readings: list[TemperatureReading], actions: dict, names: dict, tz: str) -> tuple[list[tuple[str, str]], list[dict], list[tuple[str, str]]]:
    """One row per visit, one column per check: the oil's TPM, temperature and condition side by side instead of on three lines."""
    checks: dict[int, TemperatureReading] = {}
    for r in readings:
        checks.setdefault(r.schedule_id, r)
    label = {sid: r.stage[:1].upper() + r.stage[1:].replace("_", " ") + (f" ({r.unit})" if r.unit and r.value_type == "number" else "") for sid, r in checks.items()}
    visits = _visits(readings)
    any_reference = any(r.reference for r in readings)
    rows = []
    for visit in visits:
        first = visit[0]
        when = timeutil.local_text(first.recorded_at, tz)
        row: dict = {"date": when[:11], "time": when[12:]}
        tones = {}
        for r in visit:
            row[f"c{r.schedule_id}"] = describe(r)
            tones[f"c{r.schedule_id}"] = _tone(r)
        failed = any(not r.passed for r in visit)
        row["result"] = "FAIL" if failed else "Pass"
        tones["result"] = "bad" if failed else "ok"
        row["reference"] = next((r.reference for r in visit if r.reference), "")
        row["recorded_by"] = names.get(first.recorded_by, "")
        row["late"] = _late_text(max((r.late_minutes or 0 for r in visit), default=0))
        if row["late"]:
            tones["late"] = "bad"  # red, as a late checklist task is
        rejected = next((r for r in visit if r.rejected_at), None)
        if rejected:
            row["approved_by"] = f"Rejected by {names.get(rejected.rejected_by, '')}: {rejected.reject_reason}"
        elif all(r.reviewed_at for r in visit):
            last = max(visit, key=lambda r: r.reviewed_at)
            row["approved_by"] = f"{names.get(last.reviewed_by, '')} {timeutil.local_text(last.reviewed_at, tz)}".strip()
        else:
            row["approved_by"] = "Awaiting approval"
        taken = []
        for r in visit:
            a = actions.get(r.id)
            if a:
                taken.append(f"{a.action} ({names.get(a.taken_by, '')}, {a.status.replace('_', ' ')})" if a.action else a.status.replace("_", " "))
        row["corrective_action"] = "; ".join(dict.fromkeys(taken))  # two readings failing together share one action
        row["_tone"] = tones
        rows.append(row)
    columns = [("date", "Date"), ("time", "Time")] + [(f"c{sid}", label[sid]) for sid in checks] + [("result", "Result")]
    columns += [("reference", "Item / batch")] if any_reference else []
    columns += ([("late", "Late by")] if any(r["late"] for r in rows) else []) + [("recorded_by", "Recorded by"), ("approved_by", "Approved by"), ("corrective_action", "Corrective action")]
    ranges = []
    for sid, r in checks.items():
        if r.value_type == "number":
            values = [x.value for x in readings if x.schedule_id == sid and x.value is not None]
            if values:
                ranges.append((f"{label[sid]}: lowest to highest", f"{min(values).normalize():f} to {max(values).normalize():f}"))
    return columns, rows, ranges


def _batch_rows(db: Session, readings: list[TemperatureReading], lead: set[int], names: dict, tz: str) -> tuple[list[tuple[str, str]], list[dict], dict]:
    """One row per batch for a log with a start and a finish (cooling, reheating, defrosting): the time in and its reading beside the time out and its reading.
    A finish whose start is not in the list gets a row of its own with the start left blank, and a second finish of one start (a retest) a row below the first."""
    in_list = {r.id: r for r in readings}
    starts = [r for r in readings if r.schedule_id in lead]
    finishes: dict[int, list[TemperatureReading]] = {}
    if starts:
        for f in db.scalars(select(TemperatureReading).where(TemperatureReading.start_reading_id.in_([r.id for r in starts])).order_by(TemperatureReading.recorded_at)):
            finishes.setdefault(f.start_reading_id, []).append(f)
    units: list[tuple[TemperatureReading | None, TemperatureReading | None]] = []
    for r in readings:
        if r.schedule_id in lead:
            done = finishes.get(r.id, [])
            units.append((r, done[0] if done else None))
            units += [(None, extra) for extra in done[1:]]
        elif r.start_reading_id not in in_list or in_list[r.start_reading_id].schedule_id not in lead:
            units.append((None, r))  # its start is outside the period or was filtered out
    ids = [x.id for u in units for x in u if x]
    actions = {a.reading_id: a for a in db.scalars(select(CorrectiveAction).where(CorrectiveAction.reading_id.in_(ids)))} if ids else {}
    probes = dict(db.execute(select(Probe.id, Probe.code).where(Probe.id.in_({x.probe_id for u in units for x in u if x and x.probe_id}))).all())
    rows = []  # a finish on the same day as its start shows the time alone
    for first, last in units:
        both = [x for x in (first, last) if x]
        lead_reading = first or last
        when = timeutil.local_text(lead_reading.recorded_at, tz)
        failed = any(not x.passed for x in both)
        row: dict = {"date": when[:11], "reference": next((x.reference for x in both if x.reference), ""),
                     "time_in": when[12:] if first else "", "start": describe(first) if first else "", "start_limits": _limits(first) if first else "",
                     "time_out": ((lambda t: t[12:] if t[:11] == when[:11] else t)(timeutil.local_text(last.recorded_at, tz))) if last else "Pending", "finish": describe(last) if last else "", "finish_limits": _limits(last) if last else "",
                     "duration": _elapsed(first, last),
                     "result": "FAIL" if failed else "Pass", "late": _late_text(max((x.late_minutes or 0 for x in both), default=0)),
                     "recorded_by": " / ".join(dict.fromkeys(names.get(x.recorded_by, "") for x in both)),
                     "probe": ", ".join(dict.fromkeys(probes[x.probe_id] for x in both if x.probe_id in probes))}
        tones = {"result": "bad" if failed else "ok"}
        if first:
            tones["start"] = _tone(first)
        if last:
            tones["finish"] = _tone(last)
        if row["late"]:
            tones["late"] = "bad"
        rejected = next((x for x in both if x.rejected_at), None)
        if rejected:
            row["approved_by"] = f"Rejected by {names.get(rejected.rejected_by, '')}: {rejected.reject_reason}"
        elif all(x.reviewed_at for x in both):
            newest = max(both, key=lambda x: x.reviewed_at)
            row["approved_by"] = f"{names.get(newest.reviewed_by, '')} {timeutil.local_text(newest.reviewed_at, tz)}".strip()
        else:
            row["approved_by"] = "Awaiting approval"
        taken = []
        for x in both:
            a = actions.get(x.id)
            if a:
                taken.append(f"{a.action} ({names.get(a.taken_by, '')}, {a.status.replace('_', ' ')})" if a.action else a.status.replace("_", " "))
        row["corrective_action"] = "; ".join(dict.fromkeys(taken))
        row["_tone"] = tones
        row["_failed"] = failed
        row["_open"] = not rejected and not all(x.reviewed_at for x in both)
        row["_waiting"] = bool(first and not last)
        rows.append(row)
    def heading(side: int, plain: str) -> str:
        """The check's own name when every batch used the same one (Out of refrigeration, Core temperature after reheating), else Start or Finish."""
        stages = {u[side].stage for u in units if u[side]}
        name = next(iter(stages)).replace("_", " ").capitalize() if len(stages) == 1 else plain
        return plain if name.lower() in ("time in", "time out") else name
    columns = [("date", "Date"), ("reference", "Item / batch"), ("time_in", "Time in"), ("start", heading(0, "Start")), ("start_limits", "Start limits"), ("time_out", "Time out"),
               ("finish", heading(1, "Finish")), ("finish_limits", "Finish limits"), ("duration", "Time in to time out"), ("result", "Result")]
    columns += [("probe", "Probe")] if any(r["probe"] for r in rows) else []
    columns += [("late", "Late by")] if any(r["late"] for r in rows) else []
    columns += [("recorded_by", "Recorded by"), ("approved_by", "Approved by"), ("corrective_action", "Corrective action")]
    totals = {"batches": len(rows), "failed": sum(r["_failed"] for r in rows), "open": sum(r["_open"] for r in rows), "waiting": sum(r["_waiting"] for r in rows)}
    for r in rows:
        for k in ("_failed", "_open", "_waiting"):
            del r[k]
    return columns, rows, totals


METHOD_LABEL = {"ice_point": "Ice point (0 °C)", "boiling_point": "Boiling point (100 °C)", "reference": "Other reference"}


def _calibration_groups(db: Session, locations: list[Location], day_from: date, day_to: date, status: str | None) -> list[dict]:
    """One table per location: every probe check in the period, a failure tinted red."""
    names = _names(db)
    groups = []
    for loc in locations:
        start, end = _bounds(day_from, day_to, loc.timezone)
        rows = []
        for c, probe in db.execute(select(ProbeCalibration, Probe).join(Probe, Probe.id == ProbeCalibration.probe_id).where(
                Probe.location_id == loc.id, ProbeCalibration.calibrated_at >= start, ProbeCalibration.calibrated_at < end).order_by(ProbeCalibration.calibrated_at)):
            if (status == "passed" and not c.passed) or (status == "failed" and c.passed):
                continue
            rows.append({"when": timeutil.local_text(c.calibrated_at, loc.timezone), "probe": f"{probe.name} ({probe.code})", "method": METHOD_LABEL[c.method],
                         "reference": f"{c.reference_c.normalize():f} °C", "reading": f"{c.reading_c.normalize():f} °C", "deviation": f"{c.reading_c - c.reference_c:+.2f} °C",
                         "result": "Passed" if c.passed else "Failed", "by": names.get(c.calibrated_by, ""), "comment": c.comment or "",
                         "_tone": {"result": "ok" if c.passed else "bad"}})
        failed = sum(1 for r in rows if r["result"] == "Failed")
        groups.append({"title": f"{loc.name} - Probe calibration", "meta": [("Location", loc.name), ("Tolerance", "within 1 °C of the reference")],
                       "columns": [("when", "Date and time"), ("probe", "Probe"), ("method", "Method"), ("reference", "Reference"), ("reading", "Probe read"),
                                   ("deviation", "Difference"), ("result", "Result"), ("by", "Checked by"), ("comment", "Action taken")],
                       "rows": rows, "totals": [("Checks", len(rows)), ("Passed", len(rows) - failed), ("Failed", failed)]})
    return groups


def _monitoring_groups(db: Session, locations: list[Location], day_from: date, day_to: date, equipment_id: int | None,
                       status: str | None = None, kind: str | None = None, layout: str = "auto") -> list[dict]:
    """One table per monitoring point, including points with nothing recorded in the period."""
    names = _names(db)
    groups = []
    for loc in locations:
        start, end = _bounds(day_from, day_to, loc.timezone)
        stmt = select(Equipment).where(Equipment.location_id == loc.id)
        if equipment_id is not None:
            stmt = stmt.where(Equipment.id == equipment_id)
        if kind:
            stmt = stmt.where(Equipment.kind == kind)
        for eq in db.scalars(stmt.order_by(Equipment.code)):
            readings = list(db.scalars(select(TemperatureReading).where(
                TemperatureReading.equipment_id == eq.id, TemperatureReading.recorded_at >= start,
                TemperatureReading.recorded_at < end).order_by(TemperatureReading.recorded_at)))
            if status:
                readings = [r for r in readings if READING_STATUS[status](r)]
            if not readings and (status or not eq.active):
                continue
            actions = {a.reading_id: a for a in db.scalars(select(CorrectiveAction).where(
                CorrectiveAction.reading_id.in_([r.id for r in readings])))}
            lead = set(db.scalars(select(EquipmentSchedule.id).where(EquipmentSchedule.equipment_id == eq.id, EquipmentSchedule.phase == "start")))  # the time-in checks
            time_out = dict(db.execute(select(TemperatureReading.start_reading_id, func.min(TemperatureReading.recorded_at)).where(
                TemperatureReading.start_reading_id.in_([r.id for r in readings if r.schedule_id in lead]))
                .group_by(TemperatureReading.start_reading_id)).all()) if lead else {}
            visits = _visits(readings)
            if layout != "lines" and not lead and any(len(v) > 1 for v in visits):  # a log that measures several things per visit reads best with one row per visit
                grid_columns, grid_rows, ranges = _grid_rows(db, eq, readings, actions, names, loc.timezone)
                missed = None if status else missed_checks(db, eq, day_from, day_to, timeutil.utc_now())
                if missed:  # one red row for each time a check was due and nothing was recorded
                    when_due = sorted({slot for slot, _ in missed})
                    gap = [(slot, {"date": (w := timeutil.local_text(slot, loc.timezone))[:11], "time": w[12:], "result": "MISSED", "reference": "", "recorded_by": "", "late": "", "approved_by": "",
                                   "corrective_action": "", "_tone": {"result": "bad"}}) for slot in when_due]
                    grid_rows = [row for _, row in sorted([(v[0].recorded_at, row) for v, row in zip(visits, grid_rows)] + gap, key=lambda pair: pair[0])]
                failed_visits = sum(1 for v in visits if any(not r.passed for r in v))
                groups.append({
                    "title": f"{loc.name} - {eq.name} ({eq.code}){' - ' + LEVEL_LABEL[eq.control_level] if eq.control_level in LEVEL_LABEL else ''}", "layout": "grid",
                    "meta": [("Location", loc.name), ("Monitoring point", f"{eq.name} ({eq.code})"), ("Type", eq.kind), *([("Control level", LEVEL_NAME[eq.control_level])] if eq.control_level in LEVEL_NAME else []), ("Layout", "One row per check, one column per measurement")],
                    "columns": grid_columns, "rows": grid_rows,
                    "totals": [("Checks recorded", len(visits)), ("Passed", len(visits) - failed_visits), ("Failed", failed_visits),
                               ("Awaiting approval", sum(1 for v in visits if not all(r.reviewed_at for r in v) and not any(r.rejected_at for r in v)))]
                              + ([("Missed checks", len({slot for slot, _ in missed}))] if missed is not None else []) + ranges})
                continue
            if layout != "lines" and lead and readings:  # one row per batch: the time in and the time out side by side
                batch_columns, batch_rows, t = _batch_rows(db, readings, lead, names, loc.timezone)
                groups.append({
                    "title": f"{loc.name} - {eq.name} ({eq.code}){' - ' + LEVEL_LABEL[eq.control_level] if eq.control_level in LEVEL_LABEL else ''}",
                    "meta": [("Location", loc.name), ("Monitoring point", f"{eq.name} ({eq.code})"), ("Type", eq.kind), *([("Control level", LEVEL_NAME[eq.control_level])] if eq.control_level in LEVEL_NAME else []), ("Layout", "One row per batch")],
                    "columns": batch_columns, "rows": batch_rows,
                    "totals": [("Batches recorded", t["batches"]), ("Passed", t["batches"] - t["failed"]), ("Failed", t["failed"]), ("Awaiting approval", t["open"]), ("Waiting for time out", t["waiting"])]})
                continue
            probes = dict(db.execute(select(Probe.id, Probe.code).where(Probe.id.in_({r.probe_id for r in readings if r.probe_id}))).all())
            rows = []
            for r in readings:
                a = actions.get(r.id)
                taken = f"{a.action} ({names.get(a.taken_by, '')}, {a.status.replace('_', ' ')})" if a and a.action else (
                    a.status.replace("_", " ") if a else "")
                when = timeutil.local_text(r.recorded_at, loc.timezone)
                out = (timeutil.local_text(time_out[r.id], loc.timezone) if r.id in time_out else "Pending") if r.schedule_id in lead else ""
                rows.append({
                    "date": when[:11], "time": when[12:], "time_out": out, "check": r.stage[:1].upper() + r.stage[1:].replace("_", " "), "measure": r.parameter,
                    "value": describe(r), "limits": _limits(r),
                    "result": "Pass" if r.passed else "FAIL", "reference": r.reference or "",
                    "recorded_by": names.get(r.recorded_by, ""), "late": _late_text(r.late_minutes), **({"_tone": {"late": "bad"}} if r.late_minutes else {}),
                    "approved_by": f"Rejected by {names.get(r.rejected_by, '')}: {r.reject_reason}" if r.rejected_at
                    else f"{names.get(r.reviewed_by, '')} {timeutil.local_text(r.reviewed_at, loc.timezone)}".strip() if r.reviewed_at else "Awaiting approval",
                    "corrective_action": taken, "probe": probes.get(r.probe_id, "")})
            failed = sum(1 for r in readings if not r.passed)
            missed = None if status else missed_checks(db, eq, day_from, day_to, timeutil.utc_now())
            if missed:  # a check that was due and never recorded is a red row where it should have been
                gap = [(slot, {"date": (w := timeutil.local_text(slot, loc.timezone))[:11], "time": w[12:], "time_out": "", "check": sched.stage[:1].upper() + sched.stage[1:].replace("_", " "),
                               "measure": sched.parameter, "value": "-", "limits": "", "result": "MISSED", "reference": "", "recorded_by": "", "late": "", "approved_by": "",
                               "corrective_action": "", "probe": "", "_tone": {"result": "bad"}}) for slot, sched in missed]
                rows = [row for _, row in sorted([(r.recorded_at, row) for r, row in zip(readings, rows)] + gap, key=lambda pair: pair[0])]
            columns = [("date", "Date"), ("time", "Time in" if lead else "Time")] + ([("time_out", "Time out")] if lead else []) + [
                ("check", "Check"), ("measure", "Measure"), ("value", "Value"), ("limits", "Limits"), ("result", "Result"),
                ("reference", "Item / batch"), ("recorded_by", "Recorded by"), ("approved_by", "Approved by"),
                ("corrective_action", "Corrective action")]
            if probes:  # only logs that name a thermometer carry the column
                columns.insert(-3, ("probe", "Probe"))
            if any(r["late"] for r in rows):  # nothing was late, so no empty column
                columns.insert(-3, ("late", "Late by"))
            groups.append({
                "title": f"{loc.name} - {eq.name} ({eq.code}){' - ' + LEVEL_LABEL[eq.control_level] if eq.control_level in LEVEL_LABEL else ''}",
                "meta": [("Location", loc.name), ("Monitoring point", f"{eq.name} ({eq.code})"), ("Type", eq.kind), *([("Control level", LEVEL_NAME[eq.control_level])] if eq.control_level in LEVEL_NAME else [])],
                "columns": columns, "rows": rows,
                "totals": [("Checks recorded", len(readings)), ("Passed", len(readings) - failed), ("Failed", failed),
                           ("Awaiting approval", sum(1 for r in readings if not r.reviewed_at and not r.rejected_at))]
                + ([("Waiting for time out", sum(1 for r in readings if r.schedule_id in lead and r.id not in time_out))] if lead else [])
                + ([("Missed checks", len(missed))] if missed is not None else [])})
    return groups


def _stock_cost_groups(db: Session, locations: list[Location], day_from: date, day_to: date) -> list[dict]:
    """Per location and item: opening value, purchases, closing value and the cost consumed, at weighted average cost."""
    groups = []
    for loc in locations:
        start, end = _bounds(day_from, day_to, loc.timezone)
        report = cost_report(db, loc.id, start, end)
        if not report["rows"]:
            continue
        rows = [{"category": r["category"], "item": f"{r['code']} - {r['name']}", "average_cost": "" if r["average_cost"] is None else f"{r['average_cost']:.4f}",
                 "opening_value": f"{r['opening_value']:.3f}", "purchases": f"{r['purchases']:.3f}",
                 "net_transfers_returns": f"{r['returns'] + r['transfers_in'] - r['transfers_out']:.3f}",
                 "closing_value": f"{r['closing_value']:.3f}", "cost_consumed": f"{r['cost_consumed']:.3f}", "issued": f"{r['issued']:.3f}",
                 "breakage_damage": f"{r['breakage_damage']:.3f}", "count_adjustments": f"{r['count_adjustments']:.3f}"}
                for r in sorted(report["rows"], key=lambda r: (r["category"], r["code"]))]
        t = report["totals"]
        groups.append({
            "title": f"{loc.name} - Stock cost", "meta": [("Location", loc.name), ("Costing method", "Weighted average cost"), ("Purchases counted on", "Invoice date")],
            "columns": [("category", "Category"), ("item", "Item"), ("average_cost", "Average cost"), ("opening_value", "Opening value"), ("purchases", "Purchases"),
                        ("net_transfers_returns", "Returns and transfers (net)"), ("closing_value", "Closing value"),
                        ("cost_consumed", "Cost consumed"), ("issued", "of which issued"), ("breakage_damage", "of which breakage and damage"),
                        ("count_adjustments", "Count gain (+) or loss (-)")],
            "rows": rows,
            "totals": [("Opening value", f"{t['opening_value']:.3f}"), ("Purchases", f"{t['purchases']:.3f}"), ("Closing value", f"{t['closing_value']:.3f}"),
                       ("Cost consumed", f"{t['cost_consumed']:.3f}"), ("Issued", f"{t['issued']:.3f}"), ("Breakage and damage", f"{t['breakage_damage']:.3f}"),
                       ("Count gain (+) or loss (-)", f"{t['count_adjustments']:.3f}")]})
    return groups


def _stock_cost_category_groups(db: Session, locations: list[Location], day_from: date, day_to: date) -> list[dict]:
    """The cost report one line per category, per location and for all locations together."""
    columns = [("category", "Category"), ("items", "Items"), ("opening_value", "Opening value"), ("purchases", "Purchases"),
               ("closing_value", "Closing value"), ("cost_consumed", "Cost consumed"), ("share", "Share of cost"), ("issued", "of which issued"),
               ("breakage_damage", "of which breakage and damage"), ("count_adjustments", "Count gain (+) or loss (-)")]
    groups, all_totals = [], []
    together: dict[str, dict] = defaultdict(lambda: defaultdict(Decimal))
    for loc in locations:
        start, end = _bounds(day_from, day_to, loc.timezone)
        report = cost_report(db, loc.id, start, end)
        if not report["rows"]:
            continue
        for line in report["by_category"]:
            together[line["category"]]["items"] += line["items"]
            for key in MEASURES:
                together[line["category"]][key] += Decimal(str(line[key]))
        all_totals.append(report["totals"])
        groups.append(_category_group(f"{loc.name} - Stock cost by category", [("Location", loc.name), ("Costing method", "Weighted average cost"), ("Purchases counted on", "Invoice date")],
                                      columns, report["by_category"], report["totals"]))
    if len(groups) > 1:
        grand = {k: sum(Decimal(str(t[k])) for t in all_totals) for k in MEASURES}
        groups.append(_category_group("All locations - Stock cost by category",
                                      [("Locations", ", ".join(loc.name for loc in locations)), ("Costing method", "Weighted average cost"), ("Purchases counted on", "Invoice date")],
                                      columns, category_rows(together, grand["cost_consumed"]), {k: float(v) for k, v in grand.items()}))
    return groups


QTY_PARTS = ("opening_qty", "purchases_qty", "returns_qty", "transfers_in_qty", "transfers_out_qty", "issued_qty", "breakage_damage_qty", "missing_written_off_qty",
             "baseline_adjustments_qty", "count_adjustments_qty", "closing_qty")
VALUE_PARTS = ("opening_value", "purchases", "returns", "transfers_in", "transfers_out", "issued", "breakage_damage", "missing_written_off", "baseline_adjustments",
               "count_adjustments", "closing_value")


def _item_columns(with_split: bool = False) -> list[tuple[str, str]]:
    cols = [("category", "Category"), ("item", "Item"), ("average_cost", "Average cost"), ("opening_qty", "Opening qty"), ("purchases_qty", "Bought"),
            ("returns_qty", "Returns (net)"), ("transfers_in_qty", "Transfers in"), ("transfers_out_qty", "Transfers out"), ("issued_qty", "Issued"),
            ("breakage_damage_qty", "Breakage"), ("missing_written_off_qty", "Written off"), ("baseline_adjustments_qty", "Baseline"),
            ("count_adjustments_qty", "Count +/-"), ("closing_qty", "Closing qty"), ("closing_value", "Closing value")]
    return cols + ([("split", "Held at")] if with_split else [])


def _category_columns() -> list[tuple[str, str]]:
    return [("category", "Category"), ("items", "No."), ("opening_qty", "Opening qty"), ("opening_value", "Opening value"), ("purchases", "Purchases"), ("returns", "Returns (net)"),
            ("transfers_in", "Transfers in"), ("transfers_out", "Transfers out"), ("issued", "Issued"), ("breakage_damage", "Breakage and damage"),
            ("missing_written_off", "Missing or written off"), ("baseline_adjustments", "Baseline"), ("count_adjustments", "Count gain (+) or loss (-)"),
            ("closing_qty", "Closing qty"), ("closing_value", "Closing value")]


COMPARE_VALUES = (("opening_value", "Opening value"), ("purchases", "Purchases"), ("returns", "Returns (net)"), ("transfers_in", "Transfers in"),
                  ("transfers_out", "Transfers out"), ("issued", "Issued"), ("breakage_damage", "Breakage and damage"), ("missing_written_off", "Missing or written off"),
                  ("baseline_adjustments", "Baseline"), ("count_adjustments", "Count gain (+) or loss (-)"), ("closing_value", "Closing value"), ("cost_consumed", "Cost consumed"))


def _compare_group(title: str, meta: list, period: dict, year: dict, qty: tuple[int, int, int, int]) -> dict:
    """This period beside the year so far: the same lines, one column each."""
    rows = [{"measure": label, "period": f"{period[key]:.3f}", "ytd": f"{year[key]:.3f}"} for key, label in COMPARE_VALUES]
    rows[0:0] = [{"measure": "Opening qty", "period": qty[0], "ytd": qty[1]}]
    rows.append({"measure": "Closing qty", "period": qty[2], "ytd": qty[3]})
    return {"title": title, "meta": meta, "columns": [("measure", "Measure"), ("period", "This period"), ("ytd", "Year to date")], "rows": rows, "totals": []}


def _inventory_detail_groups(db: Session, locations: list[Location], day_from: date, day_to: date) -> list[dict]:
    """Location by location and item by item: opening, what came in and went out of each kind, and closing, in units and in money."""
    meta_common = [("Costing method", "Weighted average cost"), ("Purchases counted on", "Invoice date"), ("Breakage counted on", "Day reported"),
                   ("Reading the columns", "Breakage includes damage; Written off includes missing stock; Count +/- is the gain (+) or loss (-) found by counts; "
                                           "Baseline is a first count round's accepted gap; Returns are net of supplier returns")]
    per_location, rows_by_item = [], defaultdict(list)
    for loc in locations:
        start, end = _bounds(day_from, day_to, loc.timezone)
        report = cost_report(db, loc.id, start, end)
        rows = sorted(report["rows"], key=lambda r: (r["category"], r["code"]))
        if rows:
            per_location.append((loc, rows))
        for r in rows:
            rows_by_item[r["item_id"]].append((loc.name, r))

    def category_block(title: str, meta: list, rows: list[dict]) -> dict:
        sums: dict[str, dict] = {}
        for r in rows:
            s = sums.setdefault(r["category"], {"items": 0, **{k: 0 for k in (*QTY_PARTS, *VALUE_PARTS)}})
            s["items"] += 1
            for k in (*QTY_PARTS, *VALUE_PARTS):
                s[k] += r[k]
        lines = [{"category": name, "items": s["items"], **{k: (f"{s[k]:.3f}" if k in VALUE_PARTS else s[k]) for k in (*QTY_PARTS, *VALUE_PARTS)}} for name, s in sorted(sums.items())]
        total = {k: sum(s[k] for s in sums.values()) for k in (*QTY_PARTS, *VALUE_PARTS)}
        return {"title": title, "meta": meta, "columns": _category_columns(), "rows": lines,
                "totals": [("Opening value", f"{total['opening_value']:.3f}"), ("Purchases", f"{total['purchases']:.3f}"), ("Closing value", f"{total['closing_value']:.3f}"),
                           ("Closing qty", total["closing_qty"])]}

    def item_row(r: dict, split: str | None = None) -> dict:
        row = {"category": r["category"], "item": f"{r['code']} - {r['name']}", "average_cost": "" if r["average_cost"] is None else f"{r['average_cost']:.4f}",
               **{k: r[k] for k in QTY_PARTS}, "closing_value": f"{r['closing_value']:.3f}"}
        return {**row, "split": split} if split is not None else row

    groups = []
    everything = [r for _, rows in per_location for r in rows]
    year_start = date(day_to.year, 1, 1)
    compare: dict[int, dict] = {}
    if day_from > year_start:  # a period shorter than the year so far: show the year to date beside it
        for loc, rows in per_location:
            start, end = _bounds(year_start, day_to, loc.timezone)
            year = cost_report(db, loc.id, start, end)
            period = cost_report(db, loc.id, *_bounds(day_from, day_to, loc.timezone))
            compare[loc.id] = {"period": period["totals"], "year": year["totals"],
                               "qty": (sum(r["opening_qty"] for r in rows), sum(r["opening_qty"] for r in year["rows"]),
                                       sum(r["closing_qty"] for r in rows), sum(r["closing_qty"] for r in year["rows"]))}
        ytd_label = f"1 Jan to {day_to.strftime('%d %b %Y')}"
        if compare:
            total = lambda which: {k: sum(c[which][k] for c in compare.values()) for k in MEASURES}  # noqa: E731
            qty = tuple(sum(c["qty"][i] for c in compare.values()) for i in range(4))
            if len(per_location) != 1:
                groups.append(_compare_group("All locations - This period and year to date", [("Locations", ", ".join(loc.name for loc, _ in per_location)),
                                                                                           ("Year to date", ytd_label), *meta_common], total("period"), total("year"), qty))
    if len(per_location) != 1:  # one location: its own block below is the whole picture
        groups.append(category_block("All locations - Cost by category", [("Locations", ", ".join(loc.name for loc in locations)), *meta_common], everything))
    for loc, rows in per_location:
        if loc.id in compare:
            groups.append(_compare_group(f"{loc.name} - This period and year to date", [("Location", loc.name), ("Year to date", ytd_label), *meta_common],
                                         compare[loc.id]["period"], compare[loc.id]["year"], compare[loc.id]["qty"]))
        groups.append(category_block(f"{loc.name} - Cost by category", [("Location", loc.name), *meta_common], rows))
        groups.append({"title": f"{loc.name} - Stock by item", "meta": [("Location", loc.name), *meta_common], "columns": _item_columns(), "rows": [item_row(r) for r in rows],
                       "totals": [("Items", len(rows)), ("Opening qty", sum(r["opening_qty"] for r in rows)), ("Closing qty", sum(r["closing_qty"] for r in rows)),
                                  ("Closing value", f"{sum(r['closing_value'] for r in rows):.3f}")]})
    if len(per_location) > 1:
        totals_rows = []
        for item_id, parts in sorted(rows_by_item.items(), key=lambda kv: (kv[1][0][1]["category"], kv[1][0][1]["code"])):
            first = parts[0][1]
            merged = {**first, **{k: sum(p[1][k] for p in parts) for k in (*QTY_PARTS, "closing_value")}}
            held = ", ".join(f"{name} {r['closing_qty']}" for name, r in parts if r["closing_qty"])
            merged["average_cost"] = (merged["closing_value"] / merged["closing_qty"]) if merged["closing_qty"] else first["average_cost"]
            totals_rows.append(item_row(merged, held))
        groups.append({"title": "All locations - Total per item", "meta": [("Locations", ", ".join(loc.name for loc, _ in per_location)), *meta_common],
                       "columns": _item_columns(with_split=True), "rows": totals_rows,
                       "totals": [("Items", len(totals_rows)), ("Opening qty", sum(r["opening_qty"] for r in totals_rows)), ("Closing qty", sum(r["closing_qty"] for r in totals_rows)),
                                  ("Closing value", f"{sum(float(r['closing_value']) for r in totals_rows):.3f}")]})
    return groups


def _category_group(title: str, meta: list, columns: list, lines: list[dict], totals: dict) -> dict:
    rows = [{**line, **{k: f"{line[k]:.3f}" for k in MEASURES}, "share": f"{line['share']:.1f}%"} for line in lines]
    return {"title": title, "meta": meta, "columns": columns, "rows": rows,
            "totals": [("Opening value", f"{totals['opening_value']:.3f}"), ("Purchases", f"{totals['purchases']:.3f}"), ("Closing value", f"{totals['closing_value']:.3f}"),
                       ("Cost consumed", f"{totals['cost_consumed']:.3f}"), ("Breakage and damage", f"{totals['breakage_damage']:.3f}"),
                       ("Count gain (+) or loss (-)", f"{totals['count_adjustments']:.3f}")]}


def _approval_groups(db: Session, locations: list[Location], day_from: date, day_to: date, status: str | None) -> list[dict]:
    """Every approval and rejection with who decided and the comment, a table per location, for checklist tasks, monitoring readings and alerts."""
    names = _names(db)
    by_location = {loc.id: loc for loc in locations}
    groups = []
    for loc in locations:
        low, high = _bounds(day_from, day_to, loc.timezone)
        stmt = select(ApprovalRecord).where(ApprovalRecord.created_at >= low, ApprovalRecord.created_at < high).order_by(ApprovalRecord.created_at, ApprovalRecord.id)
        if status:
            stmt = stmt.where(ApprovalRecord.decision == status)
        rows = []
        for rec in db.scalars(stmt):
            if rec.subject_type == "checklist_task":
                inst = db.get(ChecklistInstance, rec.subject_id)
                if not inst or inst.location_id != loc.id:
                    continue
                task = db.get(ChecklistTask, inst.task_id)
                kind, what = "Checklist task", f"{inst.task_text or task.description} ({inst.local_date.strftime('%d %b %Y')})"
            elif rec.subject_type == "reading":
                reading = db.get(TemperatureReading, rec.subject_id)
                if not reading or reading.location_id != loc.id:
                    continue
                kind, what = "Monitoring reading", f"{db.get(Equipment, reading.equipment_id).name}: {reading.stage}, {describe(reading)}"
            elif rec.subject_type == "alert":
                alert = db.get(Notification, rec.subject_id)
                if not alert or alert.location_id != loc.id:
                    continue
                kind, what = "Alert", alert.title
            else:
                continue
            rows.append({"when": timeutil.local_text(rec.created_at, loc.timezone), "kind": kind, "what": what,
                         "decision": rec.decision.capitalize(), "by": names.get(rec.decided_by, ""), "comment": rec.reason or ""})
        if rows or by_location:
            groups.append({
                "title": f"{loc.name} - Approval decisions", "meta": [("Location", loc.name)],
                "columns": [("when", "Decided at"), ("kind", "Type"), ("what", "What"), ("decision", "Decision"), ("by", "By"), ("comment", "Comment")],
                "rows": rows,
                "totals": [("Decisions", len(rows)), ("Approved", sum(1 for r in rows if r["decision"] == "Approved")),
                           ("Rejected", sum(1 for r in rows if r["decision"] == "Rejected"))]})
    return groups


def _checklist_groups(db: Session, locations: list[Location], day_from: date, day_to: date,
                      frequency: str | None = None, employee_id: int | None = None, status: str | None = None,
                      template_id: int | None = None) -> list[dict]:
    names = _names(db)
    groups = []
    for loc in locations:
        rows_by_template: dict[str, list] = {}
        stmt = (select(ChecklistInstance, ChecklistTask, ChecklistTemplate)
                .join(ChecklistTask, ChecklistTask.id == ChecklistInstance.task_id)
                .join(ChecklistTemplate, ChecklistTemplate.id == ChecklistTask.template_id)
                .where(ChecklistInstance.location_id == loc.id, ChecklistInstance.local_date >= day_from,
                       ChecklistInstance.local_date <= day_to)
                .order_by(ChecklistInstance.local_date, ChecklistTemplate.name, ChecklistTask.id))
        if frequency:
            stmt = stmt.where(ChecklistTemplate.frequency == frequency)
        if status:
            stmt = stmt.where(ChecklistInstance.status == status)
        if template_id is not None:
            stmt = stmt.where(ChecklistTemplate.id == template_id)
        if employee_id is not None:
            emp_user = db.scalar(select(Employee.user_id).where(Employee.id == employee_id))
            stmt = stmt.where((ChecklistInstance.assigned_employee_id == employee_id) | (ChecklistInstance.completed_by == (emp_user or -1)))
        for inst, task, template in db.execute(stmt):
            rows_by_template.setdefault(f"{template.name} ({template.frequency})", []).append({
                "date": inst.local_date.strftime("%d %b %Y"), "task": inst.task_text or task.description, "status": inst.status.replace("_", " "),
                "completed_by": names.get(inst.completed_by, ""), "completed_at": timeutil.local_text(inst.completed_at, loc.timezone),
                "reading": "" if inst.reading is None else f"{inst.reading.normalize():f}",
                "comment": inst.comment or inst.waive_reason or "",
                "late": _late_text(inst.late_minutes), "late_reason": inst.late_reason or "",
                **({"_tone": {"late": "bad", "late_reason": "bad"}} if inst.late_minutes else {}),  # red, in the preview, the PDF and the Excel
                "verified_by": names.get(inst.verified_by, ""), "verified_at": timeutil.local_text(inst.verified_at, loc.timezone)})
        for title, rows in rows_by_template.items():
            counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("verified", "pending verification", "completed", "failed")}
            columns = [("date", "Date"), ("task", "Task"), ("status", "Status"), ("completed_by", "Completed by"),
                       ("completed_at", "Completed at"), ("late", "Late by"), ("late_reason", "Why late"), ("reading", "Reading"), ("comment", "Comment"),
                       ("verified_by", "Approved by"), ("verified_at", "Approved at")]
            if not any(r["reading"] for r in rows):
                columns = [c for c in columns if c[0] != "reading"]  # only tasks that ask for a measurement have one
            if not any(r["late"] for r in rows):
                columns = [c for c in columns if c[0] not in ("late", "late_reason")]  # nothing was late, so no empty columns
            groups.append({
                "title": f"{loc.name} - {title}",
                "meta": [("Location", loc.name), ("Checklist", title)],
                "columns": columns,
                "rows": rows,
                "totals": [("Tasks", len(rows)), ("Approved", counts["verified"]), ("Awaiting approval", counts["pending verification"]),
                           ("Rejected", counts["failed"])]})
    return groups


def _initials(name: str | None, legend: dict[str, str]) -> str:
    if not name:
        return ""
    base = "".join(part[0] for part in name.split()[:2]).upper() or "?"
    code, n = base, 2
    while legend.get(code, name) != name:
        code, n = f"{base}{n}", n + 1
    legend[code] = name
    return code


CHART_KEY = "Key: tick = done and approved, amber dotted tick = done, awaiting approval, red tick = recorded late (when it was approved does not matter), cross = not done or rejected, W = waived, - = not due"


def _chart_groups(db: Session, now: datetime, scope, f: Filters, day_from: date, day_to: date) -> list[dict]:
    if (day_to - day_from).days >= CHART_DAYS:
        raise ValueError(f"The completion chart covers at most {CHART_DAYS} days; use the checklist record for longer periods")
    names = _names(db)
    days = list(metrics.daterange(day_from, day_to))
    groups = []
    for win in metrics.windows(db, now, scope, f.location_id, day_from, day_to):
        stats = metrics.checklist_stats(db, win, now, f.employee_id, f.frequency)
        by_template: dict[str, dict[tuple[int, str], dict]] = {}
        exceptions: list[dict] = []
        for inst, task, tpl, state in stats["rows"]:
            if f.template_id is not None and tpl.id != f.template_id:
                continue
            title = f"{tpl.name} ({tpl.frequency})"
            row = by_template.setdefault(title, {}).setdefault((task.id, inst.task_text or task.description), {})
            row.setdefault(inst.local_date, []).append((inst, state))
            if state in ("failed", "overdue", "waived"):
                exceptions.append({"date": inst.local_date.strftime("%d %b %Y"), "task": inst.task_text or task.description,
                                   "status": {"failed": "Rejected", "overdue": "Not done", "waived": "Waived"}[state],
                                   "completed_by": names.get(inst.completed_by, ""), "approved_by": names.get(inst.verified_by, ""),
                                   "reason": inst.comment or inst.waive_reason or ""})
        for title, tasks in by_template.items():
            legend: dict[str, str] = {}
            rows, done, expected = [], 0, 0
            for (_, description), by_day in tasks.items():
                row = {"task": description}
                for i, day in enumerate(days):
                    items = by_day.get(day)
                    if not items:
                        row[f"d{i}"] = {"s": "na"}
                        continue
                    states = {state for _, state in items}
                    symbol = ("fail" if states & {"failed", "overdue"} else "pending" if "pending_verification" in states
                              else "waived" if states == {"waived"} else "ok" if states & {"verified", "completed"} else "na")
                    if symbol in ("ok", "pending") and any(inst.late_minutes for inst, _ in items):
                        symbol = "late"  # recorded after it was due: red, whether or not it has been approved
                    first = next((inst for inst, _ in items if inst.completed_by), items[0][0])
                    row[f"d{i}"] = {"s": symbol, "by": _initials(names.get(first.completed_by), legend),
                                    "ver": _initials(names.get(first.verified_by), legend)}
                    if symbol != "na" and symbol != "waived":
                        expected += 1
                        done += symbol in ("ok", "pending", "late")
                rows.append(row)
            groups.append({
                "title": f"{win.loc.name} - {title}", "layout": "chart",
                "meta": [("Location", win.loc.name), ("Checklist", title), ("Columns", "Each column is a date: weekday and day of the month"), ("Initials", ", ".join(f"{k} = {v}" for k, v in sorted(legend.items())) or "-")],
                "legend": CHART_KEY,
                "columns": [("task", "Task")] + [(f"d{i}", f"{day.strftime('%a')}\n{day.day}") for i, day in enumerate(days)],
                "rows": rows,
                "totals": [("Tasks", len(rows)), ("Completed", f"{done}/{expected}" if expected else "0/0"),
                           ("Compliance", f"{metrics.pct(done, expected)}%" if expected else "n/a")]})
        if exceptions:
            groups.append({
                "title": f"{win.loc.name} - Exceptions and follow-up", "meta": [("Location", win.loc.name)],
                "columns": [("date", "Date"), ("task", "Task"), ("status", "Status"), ("completed_by", "Completed by"),
                            ("approved_by", "Approved by"), ("reason", "Reason or comment")],
                "rows": exceptions, "totals": [("Exceptions", len(exceptions))]})
    return groups


PRESENT_STATUSES = ("present", "late", "on_duty", "missed_checkout", "unscheduled")
LEAVE_DAY_STATUSES = ("sick_leave", "annual_leave", "unpaid_leave", "other_leave")
ATTENDANCE_STATUS = {"present": lambda r: r["status"] in PRESENT_STATUSES, "late": lambda r: r["status"] == "late" or (r["late_minutes"] or 0) > 0,
                     "absent": lambda r: r["status"] == "absent", "leave": lambda r: r["status"] in LEAVE_DAY_STATUSES,
                     "week_off": lambda r: r["status"] == "week_off"}


def _attendance_groups(db: Session, now: datetime, scope, f: Filters, day_from: date, day_to: date) -> list[dict]:
    groups = []
    for win in metrics.windows(db, now, scope, f.location_id, day_from, day_to):
        stats = metrics.attendance_stats(db, win, now, f.employee_id)
        shown = [r for r in stats["rows"] if ATTENDANCE_STATUS[f.status](r)] if f.status else stats["rows"]
        if not shown:
            continue
        tz = win.loc.timezone
        rows = [{"date": r["day"].strftime("%d %b %Y"), "employee": r["name"], "shift": r["shift"] or "",
                 "status": r["status"].replace("_", " ").capitalize(),
                 "check_in": timeutil.to_local(r["check_in"], tz).strftime("%H:%M") if r["check_in"] else "",
                 "check_out": timeutil.to_local(r["check_out"], tz).strftime("%H:%M") if r["check_out"] else "",
                 "late": r["late_minutes"] or "", "worked": _hm(r["payable_minutes"]), "overtime": _hm(r["overtime_minutes"]),
                 "note": r["note"] or "", "location_check": "; ".join(dict.fromkeys(r["geo_flags"]))} for r in shown]
        groups.append({
            "title": f"{win.loc.name} - Attendance", "meta": [("Location", win.loc.name)],
            "columns": [("date", "Date"), ("employee", "Employee"), ("shift", "Shift"), ("status", "Status"), ("check_in", "In"),
                        ("check_out", "Out"), ("late", "Late (min)"), ("worked", "Worked"), ("overtime", "Overtime"), ("note", "Note"),
                        ("location_check", "Location check")],
            "rows": rows,
            "totals": [("Scheduled", stats["scheduled"]), ("Present", sum(1 for r in stats["rows"] if r["status"] in PRESENT_STATUSES)), ("Late", stats["late"]),
                       ("Absent", stats["absent"]), ("On leave", stats["on_leave"]), ("Week off", stats["week_off"])]})
    if len(groups) > 1 and not get_setting(db, "attendance.by_location"):
        totals: dict[str, int] = {}
        for g in groups:
            for label, n in g["totals"]:
                totals[label] = totals.get(label, 0) + n
        return [{"title": "Attendance", "meta": [], "columns": groups[0]["columns"], "rows": [r for g in groups for r in g["rows"]], "totals": list(totals.items())}]
    if groups and not get_setting(db, "attendance.by_location"):
        groups[0]["title"], groups[0]["meta"] = "Attendance", []
    return groups


LEAVE_STATUSES = ("sick_leave", "annual_leave", "unpaid_leave", "other_leave")


def _attendance_sheet_groups(db: Session, now: datetime, scope, f: Filters, day_from: date, day_to: date) -> list[dict]:
    """One page per employee: day totals first, then every scheduled, worked or recorded day."""
    people = {e.id: e for e in db.scalars(select(Employee))}
    sheets: dict[int, dict] = {}
    for win in metrics.windows(db, now, scope, f.location_id, day_from, day_to):
        tz = win.loc.timezone
        for r in metrics.attendance_stats(db, win, now, f.employee_id)["rows"]:
            sheet = sheets.setdefault(r["employee_id"], {"places": set(), "rows": []})
            sheet["places"].add(win.loc.name)
            sheet["rows"].append((r["day"], {
                "date": r["day"].strftime("%d %b %Y"), "weekday": r["day"].strftime("%a"),
                "status": r["status"].replace("_", " ").capitalize(), "_status": r["status"],
                "check_in": timeutil.to_local(r["check_in"], tz).strftime("%H:%M") if r["check_in"] else "",
                "check_out": timeutil.to_local(r["check_out"], tz).strftime("%H:%M") if r["check_out"] else "",
                "late": r["late_minutes"] or "", "worked": _hm(r["payable_minutes"]), "overtime": _hm(r["overtime_minutes"]),
                "note": r["note"] or ("No punch recorded" if r["status"] == "absent" and r["recorded"] is False else ""), "_minutes": r["payable_minutes"] or 0, "_over": r["overtime_minutes"] or 0, "_late": r["late_minutes"] or 0}))
    groups = []
    for emp_id, sheet in sorted(sheets.items(), key=lambda kv: people[kv[0]].full_name):
        emp = people[emp_id]
        rows = [row for _, row in sorted(sheet["rows"], key=lambda item: item[0]) if row["_status"] != "not_yet_due"]
        if not rows:
            continue
        count = lambda *statuses: sum(1 for r in rows if r["_status"] in statuses)  # noqa: E731
        totals = [("Days present", len({r["date"] for r in rows if r["_status"] in PRESENT_STATUSES})), ("Late arrivals", sum(1 for r in rows if r["_late"] and r["_status"] in PRESENT_STATUSES)),
                  ("Week off", count("week_off")), ("Absent", count("absent")), ("On leave", count(*LEAVE_STATUSES)),
                  ("Hours worked", _hm(sum(r["_minutes"] for r in rows)) or "0:00"), ("Overtime", _hm(sum(r["_over"] for r in rows)) or "0:00")]
        for r in rows:
            for private in ("_status", "_minutes", "_over", "_late"):
                del r[private]
        groups.append({
            "title": f"{emp.full_name} ({emp.employee_code})", "layout": "sheet", "page_break": True, "summary_first": True,
            "meta": [("Employee", emp.full_name), ("Employee ID", emp.employee_code), ("Job title", emp.job_title),
                     *([("Company", emp.company)] if emp.company else []),
                     ("Location", ", ".join(sorted(sheet["places"])))],
            "columns": [("date", "Date"), ("weekday", "Day"), ("status", "Status"), ("check_in", "In"), ("check_out", "Out"),
                        ("late", "Late (min)"), ("worked", "Worked"), ("overtime", "Overtime"), ("note", "Note")],
            "rows": rows, "totals": totals})
    return groups


def _late_text(minutes: int | None) -> str:
    """The same wording as the app: "45 min", "1 h 05 min"."""
    return "" if not minutes else f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def _elapsed(first, last) -> str:
    """How long a batch took from its time in to its time out, in the app's wording; blank until it has both."""
    if not (first and last):
        return ""
    minutes = int((last.recorded_at - first.recorded_at).total_seconds() // 60)
    return _late_text(minutes) or "under 1 min"


def _hm(minutes: int | None) -> str:
    return "" if minutes is None else f"{minutes // 60}:{minutes % 60:02d}"


def _money(value) -> str:
    return "" if value is None else f"{value:.3f}"


def _receipt_groups(db: Session, locations: list[Location], f: Filters, day_from: date, day_to: date) -> list[dict]:
    names, suppliers = _names(db), {s.id: s.name for s in db.scalars(select(Supplier))}
    items = {i.id: i for i in db.scalars(select(InventoryItem))}
    groups = []
    for loc in locations:
        start, end = _bounds(day_from, day_to, loc.timezone)
        if f.date_by == "received":  # the day the goods arrived
            day = func.coalesce(Receipt.received_on, func.date(Receipt.received_at))
            stmt = select(Receipt).where(Receipt.location_id == loc.id, day >= day_from, day <= day_to)
        else:  # the range is of the invoice date; a document with no invoice date falls back to the day it was entered
            on, after = datetime.combine(day_from, time(0, 0)), datetime.combine(day_to + timedelta(days=1), time(0, 0))
            stmt = select(Receipt).where(Receipt.location_id == loc.id, or_(
                and_(Receipt.invoice_date.is_not(None), Receipt.invoice_date >= on, Receipt.invoice_date < after),
                and_(Receipt.invoice_date.is_(None), Receipt.received_at >= start, Receipt.received_at < end)))
        if f.supplier_id is not None:
            stmt = stmt.where(Receipt.supplier_id == f.supplier_id)
        if f.status:
            stmt = stmt.where(Receipt.status == f.status)
        stmt = apply_search(stmt, f.q)
        docs = list(db.scalars(stmt.order_by(Receipt.received_at)))
        if not docs:
            continue
        rows = []
        lines_by_doc: dict[int, list] = {}  # every line of every document in one query, grouped by document
        for ln in db.scalars(select(ReceiptLine).where(ReceiptLine.receipt_id.in_([d.id for d in docs])).order_by(ReceiptLine.id)):
            lines_by_doc.setdefault(ln.receipt_id, []).append(ln)
        for doc in docs:
            kind = "Return" if doc.doc_type == "supplier_return" else "Receipt"
            for ln in lines_by_doc.get(doc.id, []):
                item = items[ln.item_id]
                rows.append({"date": (doc.received_on or timeutil.to_local(doc.received_at, loc.timezone).date()).strftime("%d %b %Y"), "type": kind, "supplier": suppliers.get(doc.supplier_id, ""),
                             "invoice": doc.invoice_number, "invoice_date": doc.invoice_date.date().isoformat() if doc.invoice_date else "", "item": f"{item.code} - {item.name}", "qty": ln.qty,
                             "unit_cost": _money(ln.unit_cost), "discount": _money(ln.discount_amount), "line_total": _money(ln.line_total),
                             "received_by": names.get(doc.received_by, ""), "status": "Void" if doc.status == "void" else "Posted"})
        posted = [d for d in docs if d.status == "posted" and d.doc_type == "receipt" and d.total is not None]
        sub = sum((d.subtotal or 0 for d in posted), 0)
        disc = sum(((d.line_discount_total or 0) + (d.discount_amount or 0) for d in posted), 0)
        groups.append({
            "title": f"{loc.name} - Receipts and invoices", "meta": [("Location", loc.name)],
            "columns": [("date", "Received"), ("type", "Type"), ("supplier", "Supplier"), ("invoice", "Invoice"), ("invoice_date", "Invoice date"), ("item", "Item"),
                        ("qty", "Qty"), ("unit_cost", "Unit cost"), ("discount", "Discount"), ("line_total", "Line total"),
                        ("received_by", "Received by"), ("status", "Status")],
            "rows": rows,
            "totals": [("Documents", len(docs)), ("Sub total", _money(sub)), ("Total discount", _money(disc)),
                       ("Invoice total (posted receipts)", _money(sum((d.total for d in posted), 0)))]})
    return groups


def _movement_groups(db: Session, locations: list[Location], f: Filters, day_from: date, day_to: date) -> list[dict]:
    names = _names(db)
    items = {i.id: i for i in db.scalars(select(InventoryItem))}
    categories = {c.id: c.name for c in db.scalars(select(InventoryCategory))}
    groups = []
    for loc in locations:
        start, end = _bounds(day_from, day_to, loc.timezone)
        # a delivery counts on its invoice date (when it has one), like the list on screen; everything else on the day it happened
        on, after = datetime.combine(day_from, time(0, 0)), datetime.combine(day_to + timedelta(days=1), time(0, 0))
        stmt = select(StockTransaction).outerjoin(Receipt, and_(Receipt.id == StockTransaction.ref_id, StockTransaction.ref_type.in_(("receipt", "receipt_void")))).where(
            StockTransaction.location_id == loc.id, or_(
                and_(Receipt.invoice_date.is_not(None), Receipt.invoice_date >= on, Receipt.invoice_date < after),
                and_(Receipt.invoice_date.is_(None), StockTransaction.occurred_at >= start, StockTransaction.occurred_at < end)))
        if f.txn_type:
            stmt = stmt.where(StockTransaction.txn_type == f.txn_type)
        if f.movement in MOVEMENTS:
            stmt = stmt.where(StockTransaction.txn_type.in_(MOVEMENTS[f.movement]))
        if f.item_id is not None:
            stmt = stmt.where(StockTransaction.item_id == f.item_id)
        txns = list(db.scalars(stmt.order_by(StockTransaction.occurred_at, StockTransaction.id)))
        if not txns:
            continue
        rows = []
        for t in txns:
            item = items[t.item_id]
            when = timeutil.local_text(t.occurred_at, loc.timezone)
            rows.append({"date": when[:11], "time": when[12:], "item": f"{item.code} - {item.name}", "category": categories.get(item.category_id, ""),
                         "type": t.txn_type.replace("_", " ").capitalize(), "qty": t.qty_delta, "by": names.get(t.user_id, ""),
                         "reason": t.reason or "", "reference": f"{t.ref_type} #{t.ref_id}" if t.ref_type else ""})
        groups.append({
            "title": f"{loc.name} - Stock movements", "meta": [("Location", loc.name)],
            "columns": [("date", "Date"), ("time", "Time"), ("item", "Item"), ("category", "Category"), ("type", "Movement"),
                        ("qty", "Qty"), ("by", "By"), ("reason", "Reason"), ("reference", "Reference")],
            "rows": rows,
            "totals": [("Movements", len(txns)), ("Stock in", sum(t.qty_delta for t in txns if t.qty_delta > 0)),
                       ("Stock out", -sum(t.qty_delta for t in txns if t.qty_delta < 0)), ("Net", sum(t.qty_delta for t in txns))]})
    return groups


def _lot_groups(db: Session, locations: list[Location], f: Filters, day_from: date, day_to: date) -> list[dict]:
    """One table per location of the lots received in the period, with their status and use-by."""
    items = dict(db.execute(select(FoodItem.id, FoodItem.name)).all())
    suppliers = dict(db.execute(select(Supplier.id, Supplier.name)).all())
    groups = []
    for loc in locations:
        start, end = _bounds(day_from, day_to, loc.timezone)
        stmt = select(Lot).where(Lot.location_id == loc.id, Lot.kind == "received", Lot.created_at >= start, Lot.created_at < end)
        if f.food_group:
            stmt = stmt.where(Lot.food_group == f.food_group)
        if f.supplier_id is not None:
            stmt = stmt.where(Lot.supplier_id == f.supplier_id)
        if f.status:
            stmt = stmt.where(Lot.status == f.status)
        lots = list(db.scalars(stmt.order_by(Lot.created_at, Lot.id)))
        if not lots:
            continue
        rows = [{"lot": lot.code, "received": timeutil.local_text(lot.created_at, loc.timezone), "food": items.get(lot.food_item_id, ""),
                 "supplier": suppliers.get(lot.supplier_id, ""), "stored": CONDITIONS[lot.condition],
                 "quantity": f"{lot.qty:f} {lot.unit or ''}".strip() if lot.qty is not None else "",
                 "arrival_temp": "" if lot.temp_c is None else f"{lot.temp_c:f} C", "use_by": timeutil.local_text(lot.use_by, loc.timezone),
                 "status": lot.status.replace("_", " ").capitalize()} for lot in lots]
        groups.append({
            "title": f"{loc.name} - Lot register", "meta": [("Location", loc.name)],
            "columns": [("lot", "Lot"), ("received", "Received"), ("food", "Food"), ("supplier", "Supplier"), ("stored", "Stored as"),
                        ("quantity", "Quantity"), ("arrival_temp", "Arrival temperature"), ("use_by", "Use by"), ("status", "Status")],
            "rows": rows,
            "totals": [("Lots", len(lots))] + [(s.replace("_", " ").capitalize(), sum(1 for lot in lots if lot.status == s)) for s in STATUS_FILTERS["lots"]]})
    return groups


def build_record(db: Session, now: datetime, scope: set[int] | None, kind: str, day_from: date, day_to: date,
                 f: Filters, prepared_by: str) -> dict:
    if kind not in KINDS:
        raise ValueError("Unknown record type")
    if day_from > day_to:
        raise ValueError("The start date is after the end date")
    if (day_to - day_from).days >= MAX_DAYS:
        raise ValueError(f"A record covers at most {MAX_DAYS} days")
    if f.status and f.status not in STATUS_FILTERS.get(kind, ()):
        raise ValueError("Unknown status for this report")
    if f.food_group and f.food_group not in GROUPS:
        raise ValueError("Unknown food group")
    locations = _locations(db, scope, f.location_id)
    if kind == "monitoring":
        groups = _monitoring_groups(db, locations, day_from, day_to, f.equipment_id, f.status, f.equipment_kind, f.layout)
    elif kind == "calibration":
        groups = _calibration_groups(db, locations, day_from, day_to, f.status)
    elif kind == "cleaning":
        groups = cleaning_groups(db, locations, day_from, day_to, now.date())
    elif kind == "allergens":
        groups = documents.dish_groups(db)
    elif kind == "certificates":
        groups = documents.groups(db, day_from, day_to)
    elif kind == "hygiene":
        groups = hygiene_groups(db, locations, day_from, day_to)
    elif kind == "pest":
        groups = pest_groups(db, locations, day_from, day_to)
    elif kind == "capa":
        groups = capa_groups(db, locations, day_from, day_to, f.status)
    elif kind == "recall":  # one lot by its code (q), or every delivery from a supplier in the period
        groups = recall_groups(db, locations, scope, f.q, f.supplier_id, day_from, day_to)
    elif kind == "lots":
        groups = _lot_groups(db, locations, f, day_from, day_to)
    elif kind == "approvals":
        groups = _approval_groups(db, locations, day_from, day_to, f.status)
    elif kind == "checklists":
        groups = _checklist_groups(db, locations, day_from, day_to, f.frequency, f.employee_id, f.status, f.template_id)
    elif kind == "checklist_chart":
        groups = _chart_groups(db, now, scope, f, day_from, day_to)
    elif kind == "attendance":
        groups = _attendance_groups(db, now, scope, f, day_from, day_to)
    elif kind == "attendance_sheet":
        groups = _attendance_sheet_groups(db, now, scope, f, day_from, day_to)
    elif kind == "stock_cost":
        groups = _stock_cost_groups(db, locations, day_from, day_to)
    elif kind == "stock_cost_category":
        groups = _stock_cost_category_groups(db, locations, day_from, day_to)
    elif kind == "inventory_detail":
        groups = _inventory_detail_groups(db, locations, day_from, day_to)
    elif kind == "receipts":
        groups = _receipt_groups(db, locations, f, day_from, day_to)
    else:
        groups = _movement_groups(db, locations, f, day_from, day_to)
    label = day_from.strftime("%d %b %Y") if day_from == day_to else f"{day_from.strftime('%d %b %Y')} to {day_to.strftime('%d %b %Y')}"
    return {"kind": kind, "title": KINDS[kind], "period": {"from": day_from.isoformat(), "to": day_to.isoformat(), "label": label},
            "locations": [loc.name for loc in locations], "prepared_by": prepared_by,
            "generated_at": now.strftime("%d %b %Y %H:%M UTC"), "groups": groups}
