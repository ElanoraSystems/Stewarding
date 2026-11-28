"""expiring certificates for suppliers and staff, illness exclusions, and the allergen matrix

Revision ID: n0e3c5a7b9d2
Revises: m9d2b4f6a8c1
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "n0e3c5a7b9d2"
down_revision: Union[str, Sequence[str], None] = "m9d2b4f6a8c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "compliance_doc",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("subject_type", sa.String(10), nullable=False),
        sa.Column("subject_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("reference", sa.String(120), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column("notes", sa.String(300), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_compliance_doc_subject_type", "compliance_doc", ["subject_type"])
    op.create_index("ix_compliance_doc_subject_id", "compliance_doc", ["subject_id"])
    op.create_table(
        "staff_exclusion",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee.id"), nullable=False),
        sa.Column("symptoms", sa.String(30), nullable=False),
        sa.Column("started_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(300), nullable=False),
        sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("symptom_free_since", sa.Date(), nullable=True),
        sa.Column("cleared_on", sa.Date(), nullable=True),
        sa.Column("cleared_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("clear_note", sa.String(300), nullable=True),
    )
    op.create_index("ix_staff_exclusion_employee_id", "staff_exclusion", ["employee_id"])
    op.create_table(
        "dish",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("name_key", sa.String(120), nullable=False, unique=True),
        sa.Column("category", sa.String(60), nullable=False),
        sa.Column("ingredients", sa.Text(), nullable=False),
        sa.Column("allergens", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("reviewed_on", sa.Date(), nullable=True),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("dish")
    op.drop_table("staff_exclusion")
    op.drop_table("compliance_doc")
