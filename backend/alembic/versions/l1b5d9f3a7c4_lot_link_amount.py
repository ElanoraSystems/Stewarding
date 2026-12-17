"""a lot made in a mix records how much of each source went in

Revision ID: l1b5d9f3a7c4
Revises: k0a4c8e2f6b3
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "l1b5d9f3a7c4"
down_revision: Union[str, Sequence[str], None] = "k0a4c8e2f6b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("lot_link") as batch:
        batch.add_column(sa.Column("qty", sa.Numeric(10, 2), nullable=True))
        batch.add_column(sa.Column("unit", sa.String(20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("lot_link") as batch:
        batch.drop_column("unit")
        batch.drop_column("qty")
