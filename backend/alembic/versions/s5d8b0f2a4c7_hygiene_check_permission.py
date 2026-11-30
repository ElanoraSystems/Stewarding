"""a role may be given the weekly hygiene checks on their own; every role that could review monitoring keeps them

Revision ID: s5d8b0f2a4c7
Revises: r4c7a9e1f3b6
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "s5d8b0f2a4c7"
down_revision: Union[str, Sequence[str], None] = "r4c7a9e1f3b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    db = op.get_bind()
    # until now the hygiene checks went with reviewing monitoring, so those roles keep doing them
    for (role_id,) in db.execute(sa.text("SELECT DISTINCT role_id FROM role_permission WHERE permission = 'temp.review'")).all():
        if not db.execute(sa.text("SELECT 1 FROM role_permission WHERE role_id = :r AND permission = 'hygiene.check'"), {"r": role_id}).first():
            db.execute(sa.text("INSERT INTO role_permission (role_id, permission) VALUES (:r, 'hygiene.check')"), {"r": role_id})


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM role_permission WHERE permission = 'hygiene.check'"))
