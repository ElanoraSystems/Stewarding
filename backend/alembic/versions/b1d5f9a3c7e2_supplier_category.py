"""suppliers are either Food or Non-Food

Revision ID: b1d5f9a3c7e2
Revises: a0c4e8b2d6f1
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b1d5f9a3c7e2"
down_revision: Union[str, Sequence[str], None] = "a0c4e8b2d6f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("supplier") as batch:
        batch.add_column(sa.Column("category", sa.String(20), nullable=False, server_default="food"))


def downgrade() -> None:
    with op.batch_alter_table("supplier") as batch:
        batch.drop_column("category")
