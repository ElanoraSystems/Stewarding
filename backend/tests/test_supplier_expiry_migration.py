"""The migration gives deliveries that came with a supplier expiry that date as their use-by, leaving portions and defrosted lots alone."""
import importlib.util
from datetime import date, datetime
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db import Base
from app.models import FoodItem, Location, Lot, User

PATH = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "d3f7b1c5e9a4_received_lots_keep_supplier_expiry.py"


def test_existing_deliveries_take_the_supplier_expiry_as_their_use_by(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/m.db")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Location(id=1, code="L1", name="Kitchen", kind="kitchen", timezone="Asia/Dubai"))
        db.add(User(id=1, email="u@example.com", password_hash="x", role_id=1))
        db.add(FoodItem(id=1, name="Lamb", food_group="red_meat"))
        db.flush()
        made = datetime(2026, 12, 3, 9, 0)
        common = dict(food_item_id=1, food_group="red_meat", location_id=1, created_by=1, created_at=made)
        db.add_all([
            Lot(id=1, code="A", kind="received", condition="frozen", expiry_on=date(2028, 2, 12), use_by=datetime(2027, 1, 2, 9, 15), **common),
            Lot(id=2, code="A-1", kind="portion", condition="frozen", expiry_on=date(2028, 2, 12), use_by=datetime(2027, 1, 2, 9, 15), **common),
            Lot(id=3, code="B", kind="received", condition="chilled_raw", expiry_on=None, use_by=datetime(2026, 12, 5, 9, 0), **common),
            Lot(id=4, code="C", kind="received", condition="thawed", expiry_on=date(2028, 2, 12), use_by=datetime(2026, 12, 6, 9, 0), thawed_at=made, **common),
        ])
        db.commit()
    with engine.begin() as conn:
        spec = importlib.util.spec_from_file_location("supplier_expiry_migration", PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
    with Session(engine) as db:
        use_by = {lot.id: lot.use_by for lot in db.scalars(select(Lot))}
    assert use_by[1] == datetime(2028, 2, 12, 20, 0)          # end of 12 Feb 2028, Dubai time
    assert use_by[2] == datetime(2027, 1, 2, 9, 15)           # a portion keeps the date it was given when cut
    assert use_by[3] == datetime(2026, 12, 5, 9, 0)           # no supplier expiry: the in-house date stays
    assert use_by[4] == datetime(2026, 12, 6, 9, 0)           # thawed lots keep the thawed shelf life


def test_a_use_by_at_midnight_after_the_expiry_day_moves_back_to_the_end_of_that_day(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/n.db")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Location(id=1, code="L1", name="Kitchen", kind="kitchen", timezone="Asia/Dubai"))
        db.add(User(id=1, email="u@example.com", password_hash="x", role_id=1))
        db.add(FoodItem(id=1, name="Lamb", food_group="red_meat"))
        db.flush()
        common = dict(food_item_id=1, food_group="red_meat", location_id=1, created_by=1, created_at=datetime(2026, 12, 3, 9, 0), kind="received", condition="frozen")
        db.add_all([
            Lot(id=1, code="A", expiry_on=date(2027, 10, 9), use_by=datetime(2027, 10, 9, 20, 0), **common),  # midnight after the 9th, Dubai time
            Lot(id=2, code="B", expiry_on=date(2027, 10, 9), use_by=datetime(2026, 12, 5, 9, 0), **common),   # an earlier in-house date stays
        ])
        db.commit()
    path = PATH.with_name("e4a8c2d6f0b7_supplier_expiry_ends_at_23_59.py")
    with engine.begin() as conn:
        spec = importlib.util.spec_from_file_location("expiry_end_migration", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
    with Session(engine) as db:
        use_by = {lot.id: lot.use_by for lot in db.scalars(select(Lot))}
    assert use_by[1] == datetime(2027, 10, 9, 19, 59)
    assert use_by[2] == datetime(2026, 12, 5, 9, 0)
