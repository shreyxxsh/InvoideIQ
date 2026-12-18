"""Data structures for the extraction stage (Milestone 2)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Optional

FIELD_NAMES = [
    "invoice_number", "invoice_date", "supplier_name", "supplier_gstin",
    "customer_name", "customer_gstin", "subtotal", "discount_total",
    "cgst", "sgst", "igst", "tax_amount", "grand_total", "round_off",
    "total_amount",
]
MONEY_FIELDS = ["subtotal", "discount_total", "cgst", "sgst", "igst", "tax_amount",
                "grand_total", "round_off", "total_amount"]


@dataclass
class Field:
    value: Any = None
    raw: Optional[str] = None
    confidence: float = 0.0
    method: str = ""            # label | position | heuristic | derived | regex_unlabeled
    page: Optional[int] = None
    bbox: Optional[list[float]] = None


@dataclass
class LineItem:
    row: int = 0
    page: int = 1
    description: Optional[str] = None
    hsn_code: Optional[str] = None
    quantity: Optional[float] = None
    uom: Optional[str] = None
    mrp: Optional[float] = None
    unit_price: Optional[float] = None
    discount: Optional[float] = None
    taxable_value: Optional[float] = None
    tax_rate: Optional[float] = None
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None
    total: Optional[float] = None
    confidence: float = 1.0
    derived: list[str] = field(default_factory=list)   # fields computed, not read
    notes: list[str] = field(default_factory=list)     # parsing problems


# Line-item values that are read from the invoice (everything except bookkeeping)
ITEM_FIELDS = [f.name for f in fields(LineItem)
               if f.name not in ("row", "page", "confidence", "derived", "notes")]


@dataclass
class Issue:
    severity: str               # error | warning | info
    field: str
    message: str


@dataclass
class ExtractedInvoice:
    source_file: str
    sha256: str
    extractor_version: str
    fields: dict[str, Field]
    items: list[LineItem]
    issues: list[Issue] = field(default_factory=list)
    needs_review: bool = False

    def value(self, name: str) -> Any:
        f = self.fields.get(name)
        return f.value if f else None

    def to_dict(self) -> dict:
        return asdict(self)
