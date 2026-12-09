"""frozen vacuum-packed portions, the SOP's extra food groups, and its shelf-life hours where none are set yet

Revision ID: g6c0e4f8b2d9
Revises: f5b9d3e7a1c8
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "g6c0e4f8b2d9"
down_revision: Union[str, Sequence[str], None] = "f5b9d3e7a1c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Food Labelling & Shelf-Life Management SOP: maximum hours (a month is 30 days). Only rules that do not exist yet are added, so settings a manager made stay.
RULES = {
    "red_meat": {"chilled_raw": 72, "vacuum_chilled": 120, "frozen": 2160, "frozen_vacuum": 4320, "thawed": 72},
    "poultry": {"chilled_raw": 48, "vacuum_chilled": 72, "frozen": 2160, "frozen_vacuum": 4320, "thawed": 48},
    "seafood": {"chilled_raw": 48, "vacuum_chilled": 72, "frozen": 1440, "frozen_vacuum": 4320, "thawed": 48},
    "mince": {"chilled_raw": 24, "frozen": 720, "thawed": 24},
    "offal": {"chilled_raw": 24, "frozen": 1440, "thawed": 24},
    "game": {"chilled_raw": 48, "frozen": 2160, "thawed": 48},
}
NOTE = "From the shelf-life SOP. Defrosted: the open chilled limit, counted from the time defrosting started."


def upgrade() -> None:
    op.add_column("lot", sa.Column("vacuum_packed", sa.Boolean(), nullable=False, server_default=sa.false()))
    db = op.get_bind()
    have = {(g, c) for g, c in db.execute(sa.text("SELECT food_group, condition FROM shelf_life_rule"))}
    table = sa.table("shelf_life_rule", sa.column("food_group", sa.String), sa.column("condition", sa.String), sa.column("hours", sa.Integer), sa.column("note", sa.String))
    rows = [{"food_group": g, "condition": c, "hours": h, "note": NOTE} for g, conds in RULES.items() for c, h in conds.items() if (g, c) not in have]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    op.execute("DELETE FROM shelf_life_rule WHERE condition = 'frozen_vacuum'")
    op.drop_column("lot", "vacuum_packed")
