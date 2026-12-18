"""Shared data structures for the OCR stage.

Coordinates are always pixels in the *page image* at the DPI recorded on the
page (digital-PDF text coordinates are scaled to match), so downstream
extraction can treat digital and OCR pages identically.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional


class InvoiceProcessingError(Exception):
    """Raised for user-facing problems (bad file, unsupported type, etc.)."""


@dataclass
class TextLine:
    text: str
    bbox: list[float]            # [x0, y0, x1, y1]
    confidence: float            # 0..1 (1.0 for embedded PDF text)
    polygon: Optional[list[list[float]]] = None  # 4 corner points, OCR only


@dataclass
class PageResult:
    page: int                    # 1-based
    method: str                  # "digital_text" | "ocr"
    width: int
    height: int
    dpi: int
    text: str
    lines: list[TextLine] = field(default_factory=list)
    avg_confidence: Optional[float] = None
    preprocessing: list[str] = field(default_factory=list)


@dataclass
class DocumentResult:
    source_file: str
    file_type: str               # "pdf" | "image"
    sha256: str
    num_pages: int
    pages: list[PageResult]
    full_text: str
    processing_time_s: float
    created_at: str
    ocr_engine: Optional[str] = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)
