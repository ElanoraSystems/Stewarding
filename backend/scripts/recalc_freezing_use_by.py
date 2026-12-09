"""Recalculates the use-by of portions that were frozen in-house from chilled food before the frozen shelf-life rule applied to them.

Those portions were capped by the supplier's chilled date; the SOP says they restart on the frozen shelf life (frozen_vacuum when vacuum packed).
Nothing is changed unless --apply is given, so run it first as a dry run and read the list:

    python -m scripts.recalc_freezing_use_by                 # dry run, prints before and after
    python -m scripts.recalc_freezing_use_by --apply         # writes the new dates, one 'edit' event per lot
    python -m scripts.recalc_freezing_use_by --lot CODE ...  # only these lots

Only active or on-hold portions are looked at. These are always left alone and listed as skipped:
  - a portion whose use-by was corrected by hand (it has an 'edit' event),
  - a portion that kept the supplier's date on purpose (its 'Kept the supplier's date' event),
  - a portion whose new date would be earlier than today's (shortening is a food-safety call, so a person does it; pass --allow-shorten to include them).
Run it on staging first (STW_DATABASE_URL pointing at the staging database), check the list, then on production.
"""
import argparse
from datetime import timedelta

from sqlalchemy import select

from app import timeutil
from app.db import SessionLocal
from app.models import Location, Lot, LotEvent, LotLink
from app.services.traceability import VACUUM_FROZEN, shelf_hours

CHILLED = ("chilled_raw", "vacuum_chilled")


def plan(db, codes=None, allow_shorten=False):
    """Returns (changes, skipped): changes are (lot, parent, new_use_by); skipped are (lot, reason)."""
    stmt = (select(Lot, Lot.id).where(Lot.kind == "portion", Lot.condition == "frozen", Lot.thawed_at.is_(None), Lot.status.in_(("active", "on_hold"))).order_by(Lot.id))
    if codes:
        stmt = stmt.where(Lot.code.in_([c.upper() for c in codes]))
    changes, skipped = [], []
    for lot, _ in db.execute(stmt).all():
        parent = db.scalar(select(Lot).join(LotLink, LotLink.parent_id == Lot.id).where(LotLink.child_id == lot.id))
        if parent is None or parent.condition not in CHILLED:
            continue  # not frozen in-house from chilled: the old rule was already right
        events = list(db.scalars(select(LotEvent).where(LotEvent.lot_id == lot.id, LotEvent.kind.in_(("edit", "portioning")))))
        kinds = {e.kind for e in events if e.kind == "edit" or e.detail.startswith("Kept the supplier's date")}
        if "edit" in kinds:
            skipped.append((lot, "use-by was corrected by hand"))
            continue
        if "portioning" in kinds:
            skipped.append((lot, "kept the supplier's date on purpose"))
            continue
        hours = (shelf_hours(db, lot.food_group, VACUUM_FROZEN) if lot.vacuum_packed else None) or shelf_hours(db, lot.food_group, "frozen")
        if hours is None:
            skipped.append((lot, "no frozen shelf-life rule set"))
            continue
        new = lot.created_at + timedelta(hours=hours)
        if lot.use_by and new == lot.use_by:
            continue
        if lot.use_by and new < lot.use_by and not allow_shorten:
            skipped.append((lot, "the new date would be earlier"))
            continue
        changes.append((lot, parent, new))
    return changes, skipped


def run(db, apply=False, codes=None, allow_shorten=False, out=print):
    changes, skipped = plan(db, codes, allow_shorten)
    tz = {l.id: l.timezone for l in db.scalars(select(Location))}
    show = lambda lot, d: timeutil.local_text(d, tz[lot.location_id]) if d else "none"
    for lot, parent, new in changes:
        out(f"{lot.code:<28} from {parent.code:<20} use-by {show(lot, lot.use_by)}  ->  {show(lot, new)}")
        if apply:
            lot.use_by = new
            db.add(LotEvent(lot_id=lot.id, kind="edit", user_id=lot.created_by, at=timeutil.utc_now(),
                            detail=f"Use-by recalculated: frozen in-house from chilled restarts on the frozen shelf life; use by {show(lot, new)}"[:300]))
    for lot, why in skipped:
        out(f"SKIPPED {lot.code}: {why}")
    if apply:
        db.commit()
    out(f"{'Changed' if apply else 'Would change'} {len(changes)} lot(s); skipped {len(skipped)}." + ("" if apply else " Dry run: nothing was written. Add --apply to write."))
    return changes, skipped


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--allow-shorten", action="store_true")
    ap.add_argument("--lot", nargs="*")
    a = ap.parse_args()
    with SessionLocal() as session:
        run(session, a.apply, a.lot, a.allow_shorten)
