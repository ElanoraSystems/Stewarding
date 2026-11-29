"""evidence uploads remember who uploaded them

Revision ID: o1f4d6b8c0e3
Revises: n0e3c5a7b9d2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "o1f4d6b8c0e3"
down_revision: Union[str, Sequence[str], None] = "n0e3c5a7b9d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "upload",
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_upload_user_id", "upload", ["user_id"])


def downgrade() -> None:
    op.drop_table("upload")
