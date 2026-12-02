"""revoking an approved checklist task needs its own authority, given to the Back of House Manager

Revision ID: a0c4e8b2d6f1
Revises: z0b4d8f2a6c1
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a0c4e8b2d6f1"
down_revision: Union[str, Sequence[str], None] = "z0b4d8f2a6c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    db = op.get_bind()
    role_id = db.execute(sa.text("SELECT id FROM role WHERE name = 'manager'")).scalar()
    if role_id is not None:
        db.execute(sa.text("INSERT INTO role_permission (role_id, permission) VALUES (:r, 'checklist.revoke')"), {"r": role_id})


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM role_permission WHERE permission = 'checklist.revoke'"))
