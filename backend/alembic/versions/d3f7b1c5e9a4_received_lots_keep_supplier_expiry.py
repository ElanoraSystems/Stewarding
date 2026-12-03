"""a delivery in its original pack keeps the supplier's expiry as its use-by date

Revision ID: d3f7b1c5e9a4
Revises: c2e6a0b4d8f3
"""
from datetime import date, datetime, time, timedelta, timezone
from typing import Sequence, Union
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

revision: str = "d3f7b1c5e9a4"
down_revision: Union[str, Sequence[str], None] = "c2e6a0b4d8f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Deliveries (not thawed ones, which have their own rule) received with a supplier expiry were given the earlier in-house shelf-life date. They now carry the supplier's date (end of the expiry day,
    in the place's own time). Portion lots keep the dates they were given when they were cut."""
    db = op.get_bind()
    rows = db.execute(sa.text(
        "SELECT lot.id, lot.expiry_on, location.timezone FROM lot JOIN location ON location.id = lot.location_id "
        "WHERE lot.kind = 'received' AND lot.expiry_on IS NOT NULL AND lot.thawed_at IS NULL")).all()
    for lot_id, expiry, tz in rows:
        day = expiry if isinstance(expiry, date) else date.fromisoformat(str(expiry)[:10])
        end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=ZoneInfo(tz or "UTC")).astimezone(timezone.utc).replace(tzinfo=None)
        db.execute(sa.text("UPDATE lot SET use_by = :u WHERE id = :i"), {"u": end, "i": lot_id})


def downgrade() -> None:
    """The earlier in-house dates cannot be rebuilt from what is stored, so the supplier dates stay."""
