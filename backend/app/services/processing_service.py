"""Background OCR + extraction for an uploaded invoice."""
from __future__ import annotations

import logging
import threading
import uuid
from typing import Callable, Optional

from app.core.config import settings
from app.database import connection
from app.models import Invoice
from app.services.data_extractor import extract_invoice
from app.services.invoice_pipeline import process_document
from app.services.invoice_service import apply_extraction
from app.services.ocr_engine import get_engine
from app.services.ocr_types import InvoiceProcessingError

log = logging.getLogger("invoiceiq.processing")
_lock = threading.Lock()                 # OCR engines are not thread-safe: one document at a time
_engine = None
_factory_override: Optional[Callable] = None


def set_engine_factory(factory: Optional[Callable]) -> None:
    """Tests / alternative engines can inject their own OCR engine."""
    global _engine, _factory_override
    _factory_override, _engine = factory, None


def _get_engine():
    global _engine
    if _engine is None:
        _engine = (_factory_override or (lambda: get_engine(settings.ocr_engine)))()
    return _engine


def _mark_failed(invoice_id: uuid.UUID, message: str) -> None:
    """Record a failure in a fresh session (the working one may be in a broken transaction)."""
    db = connection.SessionLocal()
    try:
        inv = db.get(Invoice, invoice_id)
        if inv is not None:
            inv.processing_status, inv.error_message = "failed", message[:1000]
            db.commit()
    except Exception:
        log.exception("Could not even record the failure for %s", invoice_id)
    finally:
        db.close()


def process_invoice(invoice_id: uuid.UUID) -> None:
    message = None
    db = connection.SessionLocal()
    try:
        inv = db.get(Invoice, invoice_id)
        if inv is None:
            return
        with _lock:
            doc = process_document(inv.file_path, _get_engine, dpi=settings.ocr_dpi,
                                   enhance=settings.ocr_enhance)
        apply_extraction(db, inv, doc, extract_invoice(doc))
        db.commit()
    except InvoiceProcessingError as exc:       # expected: bad file, OCR engine missing, ...
        db.rollback()
        message = str(exc)
    except Exception as exc:                    # unexpected, including errors raised by commit()
        db.rollback()
        log.exception("Processing failed for %s", invoice_id)
        message = f"Unexpected error: {exc}"
    finally:
        db.close()
    if message:
        _mark_failed(invoice_id, message)
