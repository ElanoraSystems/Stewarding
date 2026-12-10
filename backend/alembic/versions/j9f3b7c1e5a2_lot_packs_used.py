"""how many packs of a portion lot have been used so far

Revision ID: j9f3b7c1e5a2
Revises: i8e2a6b0d4f1
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "j9f3b7c1e5a2"
down_revision: Union[str, Sequence[str], None] = "i8e2a6b0d4f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("lot") as batch:
        batch.add_column(sa.Column("packs_used", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("lot") as batch:
        batch.drop_column("packs_used")
