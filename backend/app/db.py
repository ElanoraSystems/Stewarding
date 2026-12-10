from sqlalchemy import create_engine, event
from sqlalchemy import inspect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings

_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=_args)

if settings.database_url.startswith("sqlite"):

    @event.listens_for(engine, "connect")
    def _fk_on(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")


@event.listens_for(Session, "before_flush")
def _drop_nul_characters(session, _context, _instances):
    """PostgreSQL cannot store a NUL character in text (SQLite can), and text pasted from Word or a PDF sometimes carries one: drop it, the same on both databases."""
    for obj in [*session.new, *session.dirty]:
        for attr in inspect(obj).mapper.column_attrs:
            value = getattr(obj, attr.key, None)
            if isinstance(value, str) and "\x00" in value:
                setattr(obj, attr.key, value.replace("\x00", ""))


SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    with SessionLocal() as db:
        yield db
