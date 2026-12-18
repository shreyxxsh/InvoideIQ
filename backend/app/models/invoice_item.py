from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Optional

from sqlalchemy import JSON, Float, ForeignKey, Integer, Numeric, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base
from app.models.invoice import MONEY


RATE = Numeric(14, 4)     # per-unit prices may carry more than 2 decimals


class InvoiceItem(Base):
    __tablename__ = "invoice_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    row_no: Mapped[int] = mapped_column(Integer)
    description: Mapped[Optional[str]] = mapped_column(Text)
    hsn_code: Mapped[Optional[str]] = mapped_column(String(12))
    quantity: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 3))
    uom: Mapped[Optional[str]] = mapped_column(String(20))
    mrp: Mapped[Optional[Decimal]] = mapped_column(RATE)
    unit_price: Mapped[Optional[Decimal]] = mapped_column(RATE)
    discount: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    taxable_value: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    tax_rate: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2))
    cgst: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    sgst: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    igst: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    total: Mapped[Optional[Decimal]] = mapped_column(MONEY)
    confidence: Mapped[Optional[float]] = mapped_column(Float)
    derived: Mapped[list] = mapped_column(JSON, default=list)

    invoice = relationship("Invoice", back_populates="items")
