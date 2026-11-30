from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from .core import ts


class HygieneItem(Base):
    """One thing a checker looks at in a weekly personal hygiene check, for example "Hair covered"."""

    __tablename__ = "hygiene_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(120))
    critical: Mapped[bool] = mapped_column(Boolean, default=False)  # a "No" here means the person should be off food work
    position: Mapped[int] = mapped_column(default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class HygieneCheck(Base):
    """A signed weekly check of one employee, filled in by a checker and signed by both."""

    __tablename__ = "hygiene_check"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employee.id"), index=True)
    week_start: Mapped[date] = mapped_column(Date, index=True)  # the Monday of the week the check counts for
    checked_on: Mapped[date] = mapped_column(Date)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    checker_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    result: Mapped[str] = mapped_column(String(10))  # pass or fail
    notes: Mapped[str] = mapped_column(String(300), default="")
    employee_signature: Mapped[str] = mapped_column(String(60))  # an uploaded image
    checker_signature: Mapped[str] = mapped_column(String(60))  # empty when the check was signed off digitally
    created_at: Mapped[datetime] = ts()
    signoff: Mapped[str] = mapped_column(String(10), default="signature")  # signature: both drew a signature. digital: the checker is recorded from their login and the employee answers on their own screen
    response: Mapped[str] = mapped_column(String(12), default="signed")  # signed, or for a digital check: pending, acknowledged or disputed
    responded_at: Mapped[datetime | None] = mapped_column(DateTime)
    response_note: Mapped[str] = mapped_column(String(300), default="")  # why the employee disputes it
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    resolution_note: Mapped[str] = mapped_column(String(300), default="")


class HygieneAnswer(Base):
    """One answer in a check. The wording is copied so editing the list later never changes a signed record."""

    __tablename__ = "hygiene_answer"
    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("hygiene_check.id"), index=True)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("hygiene_item.id"))
    label: Mapped[str] = mapped_column(String(120))
    critical: Mapped[bool] = mapped_column(Boolean, default=False)
    ok: Mapped[bool] = mapped_column(Boolean)
    note: Mapped[str] = mapped_column(String(200), default="")


class HygieneWaiver(Base):
    """A week in which an employee is not expected to be checked (leave, sickness, not working), with who said so and why. Undoing it keeps the row."""

    __tablename__ = "hygiene_waiver"
    __table_args__ = (Index("uq_hygiene_waiver_week", "employee_id", "week_start", unique=True,
                            sqlite_where=text("voided_at IS NULL"), postgresql_where=text("voided_at IS NULL")),)
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employee.id"), index=True)
    week_start: Mapped[date] = mapped_column(Date, index=True)
    reason: Mapped[str] = mapped_column(String(20))  # leave, sick, not_working or other
    note: Mapped[str] = mapped_column(String(200), default="")
    waived_by: Mapped[int] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = ts()
    voided_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime)
