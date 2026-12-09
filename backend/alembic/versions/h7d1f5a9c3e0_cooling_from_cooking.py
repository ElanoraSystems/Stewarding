"""a cooling time in can point at the cooking reading of the same dish

Revision ID: h7d1f5a9c3e0
Revises: g6c0e4f8b2d9
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "h7d1f5a9c3e0"
down_revision: Union[str, Sequence[str], None] = "g6c0e4f8b2d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("temperature_reading") as batch:
        batch.add_column(sa.Column("cooked_from_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_reading_cooked_from", "temperature_reading", ["cooked_from_id"], ["id"])
        batch.create_index("ix_temperature_reading_cooked_from_id", ["cooked_from_id"])


def downgrade() -> None:
    with op.batch_alter_table("temperature_reading") as batch:
        batch.drop_index("ix_temperature_reading_cooked_from_id")
        batch.drop_constraint("fk_reading_cooked_from", type_="foreignkey")
        batch.drop_column("cooked_from_id")
