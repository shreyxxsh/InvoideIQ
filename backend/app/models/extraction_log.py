from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, DateTime, Float, ForeignKey, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base
from app.models.invoice import utcnow


class ExtractionLog(Base):
    """One row per processing run (initial upload and every reprocess)."""
    __tablename__ = "extraction_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    raw_text: Mapped[Optional[str]] = mapped_column(Text)
    extraction_method: Mapped[Optional[str]] = mapped_column(String(30))   # digital_text | ocr | mixed
    ocr_engine: Mapped[Optional[str]] = mapped_column(String(30))
    confidence_score: Mapped[Optional[float]] = mapped_column(Float)
    processing_time: Mapped[Optional[float]] = mapped_column(Float)
    pages_meta: Mapped[Optional[list]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    invoice = relationship("Invoice", back_populates="logs")


class FieldCorrection(Base):
    """Every human correction: labelled data for measuring/improving extraction."""
    __tablename__ = "field_corrections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(60))                          # e.g. total_amount, items[2].quantity
    old_value: Mapped[Optional[str]] = mapped_column(Text)
    new_value: Mapped[Optional[str]] = mapped_column(Text)
    original_confidence: Mapped[Optional[float]] = mapped_column(Float)
    corrected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    invoice = relationship("Invoice", back_populates="corrections")
