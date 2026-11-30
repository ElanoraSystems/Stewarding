"""digital sign-off for hygiene checks: the checker is recorded from their login and the employee acknowledges or disputes

Revision ID: r4c7a9e1f3b6
Revises: q3b6f8d0e2a5
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "r4c7a9e1f3b6"
down_revision: Union[str, Sequence[str], None] = "q3b6f8d0e2a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("hygiene_check") as batch:  # batch mode, because SQLite cannot add a foreign-key column in place
        batch.add_column(sa.Column("signoff", sa.String(10), nullable=False, server_default="signature"))
        batch.add_column(sa.Column("response", sa.String(12), nullable=False, server_default="signed"))
        batch.add_column(sa.Column("responded_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("response_note", sa.String(300), nullable=False, server_default=""))
        batch.add_column(sa.Column("resolved_by", sa.Integer(), sa.ForeignKey("user.id", name="fk_hygiene_check_resolved_by"), nullable=True))
        batch.add_column(sa.Column("resolved_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("resolution_note", sa.String(300), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("hygiene_check") as batch:
        for column in ("resolution_note", "resolved_at", "resolved_by", "response_note", "responded_at", "response", "signoff"):
            if column == "resolved_by":
                batch.drop_constraint("fk_hygiene_check_resolved_by", type_="foreignkey")
            batch.drop_column(column)
