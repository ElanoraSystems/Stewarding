"""The cleaning schedule and its record: every active task of the checklists in the Cleaning category, what it asks for and when, and how it went over the period.
Nothing is entered twice: the tasks are the ones staff already tick off."""
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import timeutil
from ..models import ChecklistInstance, ChecklistTask, ChecklistTemplate, Location
from .reference import user_names

DONE = ("completed", "verified", "pending_verification")
FREQUENCY = {"per_shift": "Every shift", "daily": "Daily", "weekly": "Weekly", "custom": "Custom"}


def groups(db: Session, locations: list[Location], day_from: date, day_to: date, today: date | None = None) -> list[dict]:
    names, out = user_names(db), []
    today = today or timeutil.utc_now().date()
    for loc in locations:
        rows = []
        found = db.execute(select(ChecklistTask, ChecklistTemplate).join(ChecklistTemplate, ChecklistTemplate.id == ChecklistTask.template_id)
                           .where(ChecklistTemplate.location_id == loc.id, ChecklistTemplate.active.is_(True), ChecklistTask.active.is_(True),
                                  func.lower(ChecklistTemplate.category) == "cleaning").order_by(ChecklistTemplate.name, ChecklistTask.id)).all()
        for task, template in found:
            mine = [i for i in db.scalars(select(ChecklistInstance).where(ChecklistInstance.task_id == task.id, ChecklistInstance.local_date >= day_from,
                                                                          ChecklistInstance.local_date <= day_to))]
            done = [i for i in mine if i.status in DONE]
            missed = [i for i in mine if i.status not in DONE and i.status != "waived" and i.local_date < today]
            last = max((i for i in done if i.completed_at), key=lambda i: i.completed_at, default=None)
            rows.append({"area": template.name, "task": task.description, "method": task.instructions or "", "frequency": FREQUENCY.get(template.frequency, template.frequency),
                         "due": task.deadline_time.strftime("%H:%M") if task.deadline_time else "", "expected": len(mine), "done": len(done),
                         "late": sum(1 for i in done if i.late_minutes), "missed": len(missed),
                         "last": f"{timeutil.to_local(last.completed_at, loc.timezone):%d %b %Y} by {names.get(last.completed_by, '')}".strip() if last else "",
                         "approved": sum(1 for i in done if i.verified_by),
                         "_tone": {"missed": "bad"} if missed else {}})
        expected, done_n = sum(r["expected"] for r in rows), sum(r["done"] for r in rows)
        out.append({"title": f"{loc.name} - Cleaning schedule and record", "meta": [("Location", loc.name), ("Source", "Checklists in the Cleaning category")],
                    "columns": [("area", "Area or checklist"), ("task", "Task"), ("method", "How it is done"), ("frequency", "How often"), ("due", "Due by"), ("expected", "Due in period"),
                                ("done", "Done"), ("late", "Done late"), ("missed", "Missed"), ("last", "Last done"), ("approved", "Approved")],
                    "rows": rows, "totals": [("Cleaning tasks", len(rows)), ("Due in period", expected), ("Done", done_n), ("Done share", f"{round(100 * done_n / expected)}%" if expected else "-")],
                    "empty": "No cleaning checklists at this location. Give a checklist the Cleaning category to include it."})
    return out
