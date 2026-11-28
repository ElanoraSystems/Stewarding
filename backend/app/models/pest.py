from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from .core import ts


class PestLog(Base):
    """A pest-control contractor's visit, or a sighting by staff; a sighting opens a CAPA."""

    __tablename__ = "pest_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    logged_on: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str] = mapped_column(String(10))  # visit or sighting
    pest: Mapped[str] = mapped_column(String(20), default="none")  # rodent, cockroach, flies, ants, birds, stored_product, other, or none (a visit that found nothing)
    area: Mapped[str] = mapped_column(String(120), default="")
    details: Mapped[str] = mapped_column(Text, default="")  # what was seen or found
    action: Mapped[str] = mapped_column(Text, default="")  # what was done or advised
    contractor: Mapped[str] = mapped_column(String(120), default="")
    capa_id: Mapped[int | None] = mapped_column(ForeignKey("capa.id"))
    recorded_by: Mapped[int] = mapped_column(ForeignKey("user.id"))
    recorded_at: Mapped[datetime] = ts()
