"""Tasks ticked in a burst: a person who completes many checklist tasks within a few minutes has probably not done each one. It is only a flag for the approver."""
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ChecklistInstance
from .settings import get_setting


def bursts(db: Session, instances: list) -> dict[int, dict]:
    """For each listed task, the biggest burst it was part of: {count, minutes}. Nothing is flagged when the setting is 0."""
    count, minutes = get_setting(db, "rush.tasks"), get_setting(db, "rush.minutes")
    done = [i for i in instances if i.completed_by and i.completed_at]
    if not count or not minutes or not done:
        return {}
    window = timedelta(minutes=minutes)
    users = {i.completed_by for i in done}
    low, high = min(i.completed_at for i in done) - window, max(i.completed_at for i in done) + window
    by_user: dict[int, list] = defaultdict(list)
    for iid, uid, at in db.execute(select(ChecklistInstance.id, ChecklistInstance.completed_by, ChecklistInstance.completed_at).where(
            ChecklistInstance.completed_by.in_(users), ChecklistInstance.completed_at >= low, ChecklistInstance.completed_at <= high).order_by(ChecklistInstance.completed_at)):
        by_user[uid].append((iid, at))
    found: dict[int, dict] = {}
    for events in by_user.values():
        j = 0
        for i, (_, start) in enumerate(events):
            j = max(j, i)
            while j + 1 < len(events) and events[j + 1][1] - start <= window:
                j += 1
            size = j - i + 1
            if size >= count:
                span = round((events[j][1] - start).total_seconds() / 60)
                for iid, _ in events[i:j + 1]:
                    if size > found.get(iid, {}).get("count", 0):
                        found[iid] = {"count": size, "minutes": span}
    return {i.id: found[i.id] for i in done if i.id in found}
