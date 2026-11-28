"""the CAPA log: corrective and preventive actions

Revision ID: j6a9e1c3d5f8
Revises: i5f8d0b2c4e7
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "j6a9e1c3d5f8"
down_revision: Union[str, Sequence[str], None] = "i5f8d0b2c4e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "capa",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=True),
        sa.Column("equipment_id", sa.Integer(), sa.ForeignKey("equipment.id"), nullable=True),
        sa.Column("reading_ids", sa.JSON(), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("correction", sa.Text(), nullable=False),
        sa.Column("root_cause", sa.Text(), nullable=False),
        sa.Column("corrective", sa.Text(), nullable=False),
        sa.Column("preventive", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("occurrences", sa.Integer(), nullable=False),
        sa.Column("raised_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("raised_at", sa.DateTime(), nullable=False),
        sa.Column("submitted_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("verified_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("verification_note", sa.String(300), nullable=True),
    )
    for column in ("source", "location_id", "equipment_id", "status"):
        op.create_index(f"ix_capa_{column}", "capa", [column])


def downgrade() -> None:
    op.drop_table("capa")
