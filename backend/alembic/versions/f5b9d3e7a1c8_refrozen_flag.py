"""flag portions that were cut from a frozen lot and frozen again

Revision ID: f5b9d3e7a1c8
Revises: e4a8c2d6f0b7
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f5b9d3e7a1c8"
down_revision: Union[str, Sequence[str], None] = "e4a8c2d6f0b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("lot", sa.Column("refrozen", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("""UPDATE lot SET refrozen = :t WHERE kind = 'portion' AND condition = 'frozen'
                  AND id IN (SELECT l.child_id FROM lot_link l JOIN lot p ON p.id = l.parent_id WHERE p.condition = 'frozen')""".replace(":t", "1" if op.get_bind().dialect.name == "sqlite" else "true"))


def downgrade() -> None:
    op.drop_column("lot", "refrozen")
