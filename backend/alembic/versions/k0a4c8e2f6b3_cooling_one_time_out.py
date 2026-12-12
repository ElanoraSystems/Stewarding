"""cooling logs have one time out: 4 C or below within 2.5 hours

Existing cooling points are moved to it when their two stages are still at the old default limits; the old second stage is switched off, not deleted, so past readings keep their stage.

Revision ID: k0a4c8e2f6b3
Revises: j9f3b7c1e5a2
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "k0a4c8e2f6b3"
down_revision: Union[str, Sequence[str], None] = "j9f3b7c1e5a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW = "Cooled to 4 °C or below"


def upgrade() -> None:
    bind = op.get_bind()
    cooling = "(SELECT id FROM equipment WHERE kind = 'Cooling')"
    bind.execute(sa.text(
        f"UPDATE equipment_schedule SET stage = :new, max_value = 4, max_open_minutes = 150 "
        f"WHERE stage = 'Within 2 hours' AND phase = 'finish' AND equipment_id IN {cooling} AND max_value = 10 AND max_open_minutes = 120"), {"new": NEW})
    bind.execute(sa.text(
        f"UPDATE equipment_schedule SET active = :off WHERE stage = 'In storage within 4 hours' AND phase = 'finish' AND equipment_id IN {cooling} "
        f"AND equipment_id IN (SELECT equipment_id FROM equipment_schedule WHERE stage = :new)"), {"off": False, "new": NEW})


def downgrade() -> None:
    bind = op.get_bind()
    cooling = "(SELECT id FROM equipment WHERE kind = 'Cooling')"
    bind.execute(sa.text(
        f"UPDATE equipment_schedule SET stage = 'Within 2 hours', max_value = 10, max_open_minutes = 120 "
        f"WHERE stage = :new AND phase = 'finish' AND equipment_id IN {cooling}"), {"new": NEW})
    bind.execute(sa.text(
        f"UPDATE equipment_schedule SET active = :on WHERE stage = 'In storage within 4 hours' AND equipment_id IN {cooling}"), {"on": True})
