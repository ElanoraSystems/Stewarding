"""a lot records where its meat came from

Revision ID: c2e6a0b4d8f3
Revises: b1d5f9a3c7e2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c2e6a0b4d8f3"
down_revision: Union[str, Sequence[str], None] = "b1d5f9a3c7e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("lot") as batch:
        batch.add_column(sa.Column("origin", sa.String(60), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("lot") as batch:
        batch.drop_column("origin")
