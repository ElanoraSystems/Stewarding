"""a supplier expiry date ends at 23:59 of that day, not at midnight after it

Revision ID: e4a8c2d6f0b7
Revises: d3f7b1c5e9a4
"""
from datetime import date, datetime, time, timedelta, timezone
from typing import Sequence, Union
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

revision: str = "e4a8c2d6f0b7"
down_revision: Union[str, Sequence[str], None] = "d3f7b1c5e9a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _utc(day: date, at: time, tz: str) -> datetime:
    return datetime.combine(day, at, tzinfo=ZoneInfo(tz or "UTC")).astimezone(timezone.utc).replace(tzinfo=None)


def upgrade() -> None:
    """Lots whose use-by is exactly midnight after the supplier's expiry day (it read a day late) now end at 23:59 on the expiry day itself."""
    db = op.get_bind()
    rows = db.execute(sa.text(
        "SELECT lot.id, lot.expiry_on, lot.use_by, location.timezone FROM lot JOIN location ON location.id = lot.location_id "
        "WHERE lot.expiry_on IS NOT NULL AND lot.use_by IS NOT NULL")).all()
    for lot_id, expiry, use_by, tz in rows:
        day = expiry if isinstance(expiry, date) else date.fromisoformat(str(expiry)[:10])
        old = _utc(day + timedelta(days=1), time(0), tz)
        current = use_by if isinstance(use_by, datetime) else datetime.fromisoformat(str(use_by))
        if current == old:
            db.execute(sa.text("UPDATE lot SET use_by = :u WHERE id = :i"), {"u": _utc(day, time(23, 59), tz), "i": lot_id})


def downgrade() -> None:
    pass
