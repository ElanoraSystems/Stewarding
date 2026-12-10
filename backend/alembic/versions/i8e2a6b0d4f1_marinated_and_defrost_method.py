"""a portion can be marinated (shorter shelf life) and a defrost records its method

Revision ID: i8e2a6b0d4f1
Revises: h7d1f5a9c3e0
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "i8e2a6b0d4f1"
down_revision: Union[str, Sequence[str], None] = "h7d1f5a9c3e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("lot") as batch:
        batch.add_column(sa.Column("marinated", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("defrost_method", sa.String(40), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("lot") as batch:
        batch.drop_column("defrost_method")
        batch.drop_column("marinated")
