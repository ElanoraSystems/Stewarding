"""weeks an employee is not expected to have a hygiene check (leave, sickness, not working)

Revision ID: q3b6f8d0e2a5
Revises: p2a5e7c9d1f4
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "q3b6f8d0e2a5"
down_revision: Union[str, Sequence[str], None] = "p2a5e7c9d1f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hygiene_waiver",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id"), nullable=False),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(20), nullable=False),
        sa.Column("note", sa.String(200), nullable=False),
        sa.Column("waived_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("voided_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("voided_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_hygiene_waiver_employee_id", "hygiene_waiver", ["employee_id"])
    op.create_index("ix_hygiene_waiver_week_start", "hygiene_waiver", ["week_start"])
    op.create_index("uq_hygiene_waiver_week", "hygiene_waiver", ["employee_id", "week_start"], unique=True,
                    sqlite_where=sa.text("voided_at IS NULL"), postgresql_where=sa.text("voided_at IS NULL"))


def downgrade() -> None:
    op.drop_table("hygiene_waiver")
