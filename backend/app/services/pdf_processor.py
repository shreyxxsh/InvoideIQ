"""PDF handling: detect embedded text, extract it with coordinates, or render
pages to images for OCR."""
from __future__ import annotations

from pathlib import Path

import numpy as np

try:
    import pymupdf  # PyMuPDF >= 1.24.3
except ImportError:  # older installs
    import fitz as pymupdf

from .ocr_types import InvoiceProcessingError, TextLine

MIN_TEXT_CHARS = 25          # fewer non-space chars => treat page as scanned
MAX_GARBAGE_RATIO = 0.2      # too many U+FFFD / (cid:) glyphs => bad text layer
MAX_RENDER_PIXELS = 25_000_000


def open_pdf(path: str | Path):
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:  # corrupt / not a PDF
        raise InvoiceProcessingError(f"Cannot open PDF: {exc}") from exc
    if doc.needs_pass:
        doc.close()
        raise InvoiceProcessingError("PDF is password protected.")
    return doc


def has_usable_text(page) -> bool:
    """True if the page has a trustworthy embedded text layer."""
    text = page.get_text("text") or ""
    compact = "".join(text.split())
    if len(compact) < MIN_TEXT_CHARS:
        return False
    garbage = compact.count("\ufffd") + compact.count("(cid:") * 6
    return garbage / len(compact) <= MAX_GARBAGE_RATIO


def extract_digital_lines(page, dpi: int) -> tuple[list[TextLine], int, int]:
    """Extract embedded text as lines with boxes scaled to `dpi` pixels."""
    scale = dpi / 72.0
    grouped: dict[tuple[int, int], list[tuple]] = {}
    for x0, y0, x1, y1, word, block, line, _ in page.get_text("words"):
        if word.strip():
            grouped.setdefault((block, line), []).append((x0, y0, x1, y1, word))

    lines: list[TextLine] = []
    for words in grouped.values():
        words.sort(key=lambda w: w[0])
        box = [min(w[0] for w in words) * scale, min(w[1] for w in words) * scale,
               max(w[2] for w in words) * scale, max(w[3] for w in words) * scale]
        lines.append(TextLine(" ".join(w[4] for w in words), box, 1.0))

    width, height = round(page.rect.width * scale), round(page.rect.height * scale)
    return lines, width, height


def render_page(page, dpi: int) -> tuple[np.ndarray, int]:
    """Render a page to a BGR numpy image. Returns (image, dpi_used)."""
    w_pt, h_pt = page.rect.width, page.rect.height
    while dpi > 72 and (w_pt * dpi / 72) * (h_pt * dpi / 72) > MAX_RENDER_PIXELS:
        dpi = int(dpi * 0.8)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72),
                          colorspace=pymupdf.csRGB, alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    return np.ascontiguousarray(img[:, :, ::-1]), dpi  # RGB -> BGR
