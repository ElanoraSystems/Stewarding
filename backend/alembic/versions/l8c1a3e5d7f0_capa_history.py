"""a CAPA keeps its history of sends for checking, send backs and closing

Revision ID: l8c1a3e5d7f0
Revises: k7b0f2d4e6a9
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "l8c1a3e5d7f0"
down_revision: Union[str, Sequence[str], None] = "k7b0f2d4e6a9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("capa", sa.Column("history", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("capa") as batch:
        batch.drop_column("history")
