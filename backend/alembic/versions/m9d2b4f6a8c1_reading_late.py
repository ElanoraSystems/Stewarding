"""a monitoring reading remembers how late it was recorded

Revision ID: m9d2b4f6a8c1
Revises: l8c1a3e5d7f0
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "m9d2b4f6a8c1"
down_revision: Union[str, Sequence[str], None] = "l8c1a3e5d7f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("temperature_reading", sa.Column("late_minutes", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("temperature_reading") as batch:
        batch.drop_column("late_minutes")
