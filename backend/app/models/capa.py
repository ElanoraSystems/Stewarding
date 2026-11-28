from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from ..db import Base
from .core import ts


class Capa(Base):
    """A corrective and preventive action: a problem, what was done about it now, why it happened, what stops it happening again, and a check that it worked."""

    __tablename__ = "capa"
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(20), index=True)  # monitoring, checklist, complaint, audit, delivery, pest, recall or other
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"), index=True)
    equipment_id: Mapped[int | None] = mapped_column(ForeignKey("equipment.id"), index=True)  # a failed monitoring point, so later failures of it join this one
    reading_ids: Mapped[list] = mapped_column(JSON, default=list)  # the failed readings behind it, the first one opened it
    severity: Mapped[str] = mapped_column(String(10), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open, in_progress, awaiting_check, closed, or void when raised in error
    correction: Mapped[str] = mapped_column(Text, default="")  # the immediate fix: food discarded, equipment taken out of use
    root_cause: Mapped[str] = mapped_column(Text, default="")
    corrective: Mapped[str] = mapped_column(Text, default="")  # removes the cause so this problem does not come back
    preventive: Mapped[str] = mapped_column(Text, default="")  # stops the same kind of problem elsewhere
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    due_date: Mapped[date | None] = mapped_column(Date)
    occurrences: Mapped[int] = mapped_column(Integer, default=1)  # failures of the same point while this was open
    raised_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))  # none when the system opened it
    raised_at: Mapped[datetime] = ts()
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    verification_note: Mapped[str | None] = mapped_column(String(300))  # why it was accepted, sent back or voided
    history: Mapped[list | None] = mapped_column(JSON, default=list)  # each send for checking, send back, close and void, with who, when and the note
