from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Annotated, Any, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def _as_utc(d: datetime) -> datetime:
    """SQLite returns naive datetimes. They are UTC; say so, so browsers don't read them as local time."""
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d


UTCDatetime = Annotated[datetime, AfterValidator(_as_utc)]
# Reject NaN/Infinity and absurd magnitudes (a NaN used to silently wipe a total)
Money = Annotated[float, Field(ge=-1e12, le=1e12, allow_inf_nan=False)]
Name = Annotated[str, Field(max_length=255)]


class IssueOut(BaseModel):
    severity: str
    field: str
    message: str


class ItemIn(BaseModel):
    """A line item as sent by the client (all fields optional)."""
    model_config = ConfigDict(extra="forbid")
    description: Optional[Annotated[str, Field(max_length=1000)]] = None
    hsn_code: Optional[Annotated[str, Field(max_length=12)]] = None
    quantity: Optional[Money] = None
    uom: Optional[Annotated[str, Field(max_length=20)]] = None
    mrp: Optional[Money] = None
    unit_price: Optional[Money] = None
    discount: Optional[Money] = None
    taxable_value: Optional[Money] = None
    tax_rate: Optional[Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]] = None
    cgst: Optional[Money] = None
    sgst: Optional[Money] = None
    igst: Optional[Money] = None
    total: Optional[Money] = None


class ItemOut(ItemIn):
    model_config = ConfigDict(from_attributes=True, extra="ignore")
    id: uuid.UUID
    row_no: int
    confidence: Optional[float] = None
    derived: list[str] = []


class PageInfo(BaseModel):
    """Pixel size of a processed page. A field's bbox [x0, y0, x1, y1] is in this coordinate space."""
    page: int
    method: str                       # digital_text | ocr
    width: int
    height: int
    dpi: int
    avg_confidence: Optional[float] = None
    preprocessing: list[str] = []


class _InvoiceFields(BaseModel):
    """The editable invoice-level fields (shared by the update body and the detail response)."""
    invoice_number: Optional[Annotated[str, Field(max_length=100)]] = None
    invoice_date: Optional[date] = None
    supplier_name: Optional[Name] = None
    supplier_gstin: Optional[Annotated[str, Field(max_length=20)]] = None
    customer_name: Optional[Name] = None
    customer_gstin: Optional[Annotated[str, Field(max_length=20)]] = None
    subtotal: Optional[Money] = None
    discount_total: Optional[Money] = None
    cgst: Optional[Money] = None
    sgst: Optional[Money] = None
    igst: Optional[Money] = None
    tax_amount: Optional[Money] = None
    grand_total: Optional[Money] = None
    round_off: Optional[Money] = None
    total_amount: Optional[Money] = None


class InvoiceUpdate(_InvoiceFields):
    """Send only what changed. Sending a field as null clears it."""
    model_config = ConfigDict(extra="forbid")
    items: Optional[list[ItemIn]] = None


class InvoiceSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    source_file: str
    processing_status: str
    invoice_number: Optional[str] = None
    invoice_date: Optional[date] = None
    supplier_name: Optional[str] = None
    customer_name: Optional[str] = None
    total_amount: Optional[float] = None
    needs_review: bool
    issue_count: int
    duplicate_of_id: Optional[uuid.UUID] = None
    created_at: UTCDatetime


class InvoiceDetail(InvoiceSummary, _InvoiceFields):
    model_config = ConfigDict(from_attributes=True, extra="ignore")
    file_type: Optional[str] = None
    page_count: Optional[int] = None
    error_message: Optional[str] = None
    issues: list[IssueOut] = []
    field_meta: dict[str, Any] = {}
    items: list[ItemOut] = []
    pages: list[PageInfo] = []
    verified_at: Optional[UTCDatetime] = None
    updated_at: Optional[UTCDatetime] = None


class InvoiceList(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[InvoiceSummary]


class UploadResult(BaseModel):
    filename: str
    status: str                 # processing | duplicate_file | rejected
    id: Optional[uuid.UUID] = None
    duplicate_of: Optional[uuid.UUID] = None
    message: Optional[str] = None
