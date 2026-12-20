"""Milestone 1 pipeline: file in -> structured text (+boxes, confidence) out.

Per PDF page we choose the cheapest reliable route:
  * embedded text layer present  -> extract directly (fast, exact)
  * otherwise (scanned)          -> render -> preprocess -> OCR
Images always go through preprocess -> OCR.
"""
from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from . import image_processor as imgp
from . import pdf_processor as pdfp
from .layout import lines_to_text
from .ocr_engine import OCREngine
from .ocr_types import DocumentResult, InvoiceProcessingError, PageResult, TextLine

PDF_EXTENSIONS = {".pdf"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
SUPPORTED_EXTENSIONS = PDF_EXTENSIONS | IMAGE_EXTENSIONS
MAX_FILE_MB = 20
MAX_PDF_PAGES = 50


def validate_file(path: Path) -> None:
    if not path.is_file():
        raise InvoiceProcessingError(f"File not found: {path}")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise InvoiceProcessingError(
            f"Unsupported file type {path.suffix!r}. "
            f"Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
    size_mb = path.stat().st_size / 1_048_576
    if size_mb > MAX_FILE_MB:
        raise InvoiceProcessingError(
            f"File is {size_mb:.1f} MB; the limit is {MAX_FILE_MB} MB.")
    if path.stat().st_size == 0:
        raise InvoiceProcessingError("File is empty.")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ocr_page(image: np.ndarray, page_no: int, dpi: int, engine: OCREngine,
              do_preprocess: bool, debug_hook, enhance: bool = False) -> PageResult:
    steps: list[str] = []
    if do_preprocess:
        image, steps = imgp.preprocess(image, denoise=enhance, enhance_contrast=enhance)
    lines = engine.recognize(image)
    if debug_hook:
        debug_hook(page_no, image, lines)
    avg = round(sum(l.confidence for l in lines) / len(lines), 4) if lines else None
    h, w = image.shape[:2]
    return PageResult(page=page_no, method="ocr", width=w, height=h, dpi=dpi,
                      text=lines_to_text(lines), lines=lines,
                      avg_confidence=avg, preprocessing=steps)


def process_document(
    path: str | Path,
    engine_factory: Optional[Callable[[], OCREngine]] = None,
    *,
    dpi: int = 200,
    preprocess: bool = True,
    enhance: bool = False,
    force_ocr: bool = False,
    debug_dir: str | Path | None = None,
) -> DocumentResult:
    """Extract text from a PDF or image invoice."""
    start = time.perf_counter()
    path = Path(path)
    validate_file(path)

    warnings: list[str] = []
    engine: Optional[OCREngine] = None

    def get_engine() -> OCREngine:
        nonlocal engine
        if engine is None:
            if engine_factory is None:
                raise InvoiceProcessingError(
                    "This document needs OCR but no OCR engine was provided.")
            engine = engine_factory()
        return engine

    debug_hook = None
    if debug_dir:
        debug_path = Path(debug_dir)
        debug_path.mkdir(parents=True, exist_ok=True)
        debug_hook = _make_debug_hook(debug_path, path.stem)

    pages: list[PageResult] = []
    ext = path.suffix.lower()

    if ext in PDF_EXTENSIONS:
        file_type = "pdf"
        doc = pdfp.open_pdf(path)
        try:
            if doc.page_count == 0:
                raise InvoiceProcessingError("PDF has no pages.")
            n = doc.page_count
            if n > MAX_PDF_PAGES:
                warnings.append(f"PDF has {n} pages; only the first {MAX_PDF_PAGES} were processed.")
                n = MAX_PDF_PAGES
            for i in range(n):
                page = doc[i]
                if not force_ocr and pdfp.has_usable_text(page):
                    lines, w, h = pdfp.extract_digital_lines(page, dpi)
                    pages.append(PageResult(
                        page=i + 1, method="digital_text", width=w, height=h,
                        dpi=dpi, text=lines_to_text(lines), lines=lines,
                        avg_confidence=1.0))
                else:
                    image, used_dpi = pdfp.render_page(page, dpi)
                    pages.append(_ocr_page(image, i + 1, used_dpi, get_engine(),
                                           preprocess, debug_hook, enhance))
        finally:
            doc.close()
    else:
        file_type = "image"
        image = imgp.load_image(path)
        pages.append(_ocr_page(image, 1, 0, get_engine(), preprocess, debug_hook, enhance))

    for p in pages:
        if p.method == "ocr" and not p.lines:
            warnings.append(f"Page {p.page}: OCR found no text.")
        elif p.method == "ocr" and p.avg_confidence is not None and p.avg_confidence < 0.80:
            warnings.append(
                f"Page {p.page}: low average OCR confidence ({p.avg_confidence:.2f}); review carefully.")

    full_text = "\n\n".join(
        (f"--- Page {p.page} ---\n" if len(pages) > 1 else "") + p.text for p in pages)

    return DocumentResult(
        source_file=path.name, file_type=file_type, sha256=_sha256(path),
        num_pages=len(pages), pages=pages, full_text=full_text,
        processing_time_s=round(time.perf_counter() - start, 3),
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        ocr_engine=engine.name if engine else None, warnings=warnings)


def _make_debug_hook(debug_path: Path, stem: str):
    import cv2

    def hook(page_no: int, image: np.ndarray, lines: list[TextLine]) -> None:
        vis = image.copy()
        for l in lines:
            x0, y0, x1, y1 = (int(v) for v in l.bbox)
            colour = (0, 160, 0) if l.confidence >= 0.9 else (0, 140, 255) if l.confidence >= 0.7 else (0, 0, 255)
            cv2.rectangle(vis, (x0, y0), (x1, y1), colour, 2)
        imgp.save_image(debug_path / f"{stem}_p{page_no}_debug.png", vis)

    return hook
