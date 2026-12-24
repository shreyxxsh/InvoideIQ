from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

MONEY = Numeric(14, 2)
utcnow = lambda: datetime.now(timezone.utc)   # noqa: E731


class Invoice(Base):
    __tablename__ = "invoices"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_file: Mapped[str] = mapped_column(String(255))          # original upload name
    file_path: Mapped[str] = mapped_column(String(500))
    file_sha256: Mapped[str] = mapped_column(String(64), index=True)
    file_type: Mapped[Optional[str]] = mapped_column(String(10))
    page_count: Mapped[Optional[int]] = mapped_column(Integer)
    # processing | needs_review | ready | verified | failed
    processing_status: Mapped[str] = mapped_column(String(20), index=True, default="processing")
    error_message: Mapped[Optional[str]] = mapped_column(Text)

    invoice_number: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    invoice_date: Mapped[Optional[date]] = mapped_column(Date, index=True)
    supplier_name: Mapped[Optional[str]] = mapped_column(String(255), index=True)
    supplier_gstin: Mapped[Optional[str]] = mapped_column(String(20))
    customer_name: Mapped[Optional[str]] = mapped_column(String(255))
    customer_gstin: Mapped[Optional[str]] = mapped_column(String(20))
    subtotal: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    discount_total: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    cgst: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    sgst: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    igst: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    tax_amount: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    grand_total: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    round_off: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    total_amount: Mapped[Optional[Decimal]] = mapped_column(MONEY)

    issues: Mapped[list] = mapped_column(JSON, default=list)               # validation issues
    field_meta: Mapped[dict] = mapped_column(JSON, default=dict)           # per-field confidence/bbox/method
    original_extraction: Mapped[Optional[dict]] = mapped_column(JSON)      # untouched machine output (for accuracy metrics)

    # Reserved for per-shop accounts (a future users/shops table). Always NULL for now; stored from day one so
    # adding accounts later needs no data migration of existing invoices.
    owner_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, index=True)
    duplicate_of_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid, ForeignKey("invoices.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    items = relationship("InvoiceItem", back_populates="invoice", cascade="all, delete-orphan",
                         order_by="InvoiceItem.row_no", lazy="selectin")
    logs = relationship("ExtractionLog", back_populates="invoice", cascade="all, delete-orphan",
                        order_by="ExtractionLog.created_at")
    corrections = relationship("FieldCorrection", back_populates="invoice", cascade="all, delete-orphan")

    @property
    def needs_review(self) -> bool:
        return self.processing_status == "needs_review"

    @property
    def pages(self) -> list:
        """Page size/DPI of the latest OCR run. Field bboxes are in these pixel units."""
        return (self.logs[-1].pages_meta or []) if self.logs else []

    @property
    def issue_count(self) -> int:
        return sum(1 for i in (self.issues or []) if i.get("severity") != "info")
