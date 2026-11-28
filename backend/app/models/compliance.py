from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from .core import ts


class ComplianceDoc(Base):
    """A certificate or declaration with an expiry date: a supplier's licence or HACCP certificate, or a staff member's food handler card or health declaration."""

    __tablename__ = "compliance_doc"
    id: Mapped[int] = mapped_column(primary_key=True)
    subject_type: Mapped[str] = mapped_column(String(10), index=True)  # supplier or staff
    subject_id: Mapped[int] = mapped_column(index=True)  # the supplier or employee
    kind: Mapped[str] = mapped_column(String(30))
    reference: Mapped[str] = mapped_column(String(120), default="")  # certificate or licence number
    issued_on: Mapped[date | None] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)  # none for a document that does not expire
    notes: Mapped[str] = mapped_column(String(300), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)  # a renewal retires the document it replaces
    recorded_by: Mapped[int] = mapped_column(ForeignKey("user.id"))
    recorded_at: Mapped[datetime] = ts()


class StaffExclusion(Base):
    """A food handler kept off food work because of illness, until they have been free of symptoms long enough."""

    __tablename__ = "staff_exclusion"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employee.id"), index=True)
    symptoms: Mapped[str] = mapped_column(String(30))  # vomiting, diarrhoea, fever, jaundice, skin_infection or other
    started_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(String(300), default="")
    recorded_by: Mapped[int] = mapped_column(ForeignKey("user.id"))
    recorded_at: Mapped[datetime] = ts()
    symptom_free_since: Mapped[date | None] = mapped_column(Date)
    cleared_on: Mapped[date | None] = mapped_column(Date)  # none while they are still excluded
    cleared_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    clear_note: Mapped[str | None] = mapped_column(String(300))


class Dish(Base):
    """A dish on a menu with the allergens it contains or may contain, for the allergen matrix."""

    __tablename__ = "dish"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    name_key: Mapped[str] = mapped_column(String(120), unique=True)
    category: Mapped[str] = mapped_column(String(60), default="")  # starter, main, dessert, bar...
    ingredients: Mapped[str] = mapped_column(Text, default="")
    allergens: Mapped[dict] = mapped_column(JSON, default=dict)  # allergen key to "contains" or "may_contain"
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    reviewed_on: Mapped[date | None] = mapped_column(Date)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    updated_at: Mapped[datetime] = ts()
