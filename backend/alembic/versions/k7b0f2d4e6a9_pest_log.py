"""a pest-control log of contractor visits and sightings

Revision ID: k7b0f2d4e6a9
Revises: j6a9e1c3d5f8
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "k7b0f2d4e6a9"
down_revision: Union[str, Sequence[str], None] = "j6a9e1c3d5f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "pest_log",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("logged_on", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("pest", sa.String(20), nullable=False),
        sa.Column("area", sa.String(120), nullable=False),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("contractor", sa.String(120), nullable=False),
        sa.Column("capa_id", sa.Integer(), sa.ForeignKey("capa.id"), nullable=True),
        sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_pest_log_location_id", "pest_log", ["location_id"])
    op.create_index("ix_pest_log_logged_on", "pest_log", ["logged_on"])


def downgrade() -> None:
    op.drop_table("pest_log")
