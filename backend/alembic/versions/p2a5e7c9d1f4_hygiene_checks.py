"""weekly personal hygiene checks: the list of things checked, the signed checks and their answers

Revision ID: p2a5e7c9d1f4
Revises: o1f4d6b8c0e3
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "p2a5e7c9d1f4"
down_revision: Union[str, Sequence[str], None] = "o1f4d6b8c0e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hygiene_item",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("critical", sa.Boolean(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "hygiene_check",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id"), nullable=False),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("checked_on", sa.Date(), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=True),
        sa.Column("checker_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("result", sa.String(10), nullable=False),
        sa.Column("notes", sa.String(300), nullable=False),
        sa.Column("employee_signature", sa.String(60), nullable=False),
        sa.Column("checker_signature", sa.String(60), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_hygiene_check_employee_id", "hygiene_check", ["employee_id"])
    op.create_index("ix_hygiene_check_week_start", "hygiene_check", ["week_start"])
    op.create_table(
        "hygiene_answer",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("check_id", sa.Integer(), sa.ForeignKey("hygiene_check.id"), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("hygiene_item.id"), nullable=True),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("critical", sa.Boolean(), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("note", sa.String(200), nullable=False),
    )
    op.create_index("ix_hygiene_answer_check_id", "hygiene_answer", ["check_id"])


def downgrade() -> None:
    op.drop_table("hygiene_answer")
    op.drop_table("hygiene_check")
    op.drop_table("hygiene_item")
