from __future__ import annotations

import hashlib
import logging
import mimetypes
import uuid
from datetime import date
from pathlib import Path
from typing import Optional

import cv2
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.connection import get_db
from app.models import Invoice
from app.schemas.invoice_schema import (InvoiceDetail, InvoiceList, InvoiceSummary, InvoiceUpdate, UploadResult)
from app.services import invoice_service as svc
from app.services import pdf_processor as pdfp
from app.services.invoice_pipeline import PDF_EXTENSIONS, SUPPORTED_EXTENSIONS
from app.services.ocr_types import InvoiceProcessingError
from app.services.processing_service import process_invoice

router = APIRouter(prefix="/invoices", tags=["invoices"])
log = logging.getLogger("invoiceiq.api")


def _like(term: str) -> str:
    """Escape LIKE wildcards so searching for '%' or '_' matches those characters literally."""
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _get(db: Session, invoice_id: uuid.UUID) -> Invoice:
    inv = db.get(Invoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found.")
    return inv


@router.post("/upload", response_model=list[UploadResult], status_code=202)
async def upload_invoices(response: Response, background: BackgroundTasks,
                          files: list[UploadFile] = File(...), db: Session = Depends(get_db)):
    """Upload one or many invoices (PDF/JPG/PNG...). OCR runs in the background:
    poll GET /invoices/{id} until processing_status is no longer 'processing'."""
    results: list[UploadResult] = []
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    for f in files:
        name = Path(f.filename or "upload").name
        ext = Path(name).suffix.lower()
        limit_len = Invoice.__table__.c.source_file.type.length
        if len(name) > limit_len:                          # keep the extension when shortening a very long filename
            name = name[: limit_len - len(ext)] + ext
        if ext not in SUPPORTED_EXTENSIONS:
            results.append(UploadResult(filename=name, status="rejected",
                                        message=f"Unsupported type {ext!r}. Use PDF, JPG, PNG, etc."))
            continue
        limit = settings.max_upload_mb * 1_048_576
        if f.size is not None and f.size > limit:           # refuse before reading it all into memory
            results.append(UploadResult(filename=name, status="rejected",
                                        message=f"File exceeds {settings.max_upload_mb} MB."))
            continue
        data = await f.read()
        if not data:
            results.append(UploadResult(filename=name, status="rejected", message="File is empty."))
            continue
        if len(data) > limit:
            results.append(UploadResult(filename=name, status="rejected",
                                        message=f"File exceeds {settings.max_upload_mb} MB."))
            continue
        sha = hashlib.sha256(data).hexdigest()
        existing = db.scalar(select(Invoice).where(Invoice.file_sha256 == sha, Invoice.processing_status != "failed"))
        if existing:
            results.append(UploadResult(filename=name, status="duplicate_file", id=existing.id, duplicate_of=existing.id,
                                        message="This exact file was already uploaded."))
            continue
        inv_id = uuid.uuid4()
        path = settings.upload_dir / f"{inv_id}{ext}"
        path.write_bytes(data)
        db.add(Invoice(id=inv_id, source_file=name, file_path=str(path), file_sha256=sha,
                       file_type="pdf" if ext in PDF_EXTENSIONS else "image", processing_status="processing"))
        db.commit()
        background.add_task(process_invoice, inv_id)
        results.append(UploadResult(filename=name, status="processing", id=inv_id))
    if results and all(r.status == "rejected" for r in results):
        response.status_code = 422
    return results


@router.get("", response_model=InvoiceList)
def list_invoices(status: Optional[str] = None, q: Optional[str] = Query(None, description="search number/supplier/customer/file"),
                  supplier: Optional[str] = None, date_from: Optional[date] = None, date_to: Optional[date] = None,
                  needs_review: Optional[bool] = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                  db: Session = Depends(get_db)):
    cond = []
    if status:
        cond.append(Invoice.processing_status == status)
    if needs_review is not None:
        cond.append((Invoice.processing_status == "needs_review") if needs_review else (Invoice.processing_status != "needs_review"))
    if supplier:
        cond.append(Invoice.supplier_name.ilike(_like(supplier), escape="\\"))
    if date_from:
        cond.append(Invoice.invoice_date >= date_from)
    if date_to:
        cond.append(Invoice.invoice_date <= date_to)
    if q:
        like = _like(q)
        cond.append(or_(*(col.ilike(like, escape="\\") for col in
                          (Invoice.invoice_number, Invoice.supplier_name, Invoice.customer_name, Invoice.source_file))))
    total = db.scalar(select(func.count()).select_from(Invoice).where(*cond)) or 0
    rows = db.scalars(select(Invoice).where(*cond).order_by(Invoice.created_at.desc()).limit(limit).offset(offset)).all()
    return InvoiceList(total=total, limit=limit, offset=offset,
                       items=[InvoiceSummary.model_validate(r) for r in rows])


@router.get("/{invoice_id}", response_model=InvoiceDetail)
def get_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db)):
    return _get(db, invoice_id)


@router.patch("/{invoice_id}", response_model=InvoiceDetail)
def correct_invoice(invoice_id: uuid.UUID, body: InvoiceUpdate, db: Session = Depends(get_db)):
    """Apply human corrections. Re-validates; an edited invoice must be verified again."""
    inv = _get(db, invoice_id)
    if inv.processing_status in svc.NON_FINAL:
        raise HTTPException(409, f"Invoice is '{inv.processing_status}' and cannot be edited.")
    svc.update_invoice(db, inv, body.model_dump(exclude_unset=True))
    db.commit()
    return inv


@router.post("/{invoice_id}/verify", response_model=InvoiceDetail)
def verify(invoice_id: uuid.UUID, force: bool = False, db: Session = Depends(get_db)):
    """Mark as human-verified. Blocked while error-level issues remain, unless force=true."""
    inv = _get(db, invoice_id)
    reason = svc.verify_invoice(inv, force)
    if reason:
        raise HTTPException(409, reason)
    db.commit()
    return inv


@router.post("/{invoice_id}/reprocess", response_model=InvoiceSummary, status_code=202)
def reprocess(invoice_id: uuid.UUID, background: BackgroundTasks, force: bool = False, db: Session = Depends(get_db)):
    """Re-run OCR/extraction. Discards manual corrections, so verified invoices need force=true."""
    inv = _get(db, invoice_id)
    if inv.processing_status == "verified" and not force:
        raise HTTPException(409, "Invoice is verified; reprocessing would discard your corrections. Use force=true.")
    inv.processing_status, inv.error_message = "processing", None
    db.commit()
    background.add_task(process_invoice, inv.id)
    return inv


@router.delete("/{invoice_id}", status_code=204)
def delete_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db)):
    inv = _get(db, invoice_id)
    path = Path(inv.file_path)
    db.delete(inv)
    db.commit()
    try:
        path.unlink(missing_ok=True)
    except OSError:                    # e.g. file still open on Windows: the record is gone, don't fail the request
        log.warning("Could not delete stored file %s", path)
    return Response(status_code=204)


@router.get("/{invoice_id}/file")
def original_file(invoice_id: uuid.UUID, db: Session = Depends(get_db)):
    inv = _get(db, invoice_id)
    if not Path(inv.file_path).is_file():
        raise HTTPException(404, "Stored file is missing.")
    return FileResponse(inv.file_path, filename=inv.source_file,
                        media_type=mimetypes.guess_type(inv.source_file)[0] or "application/octet-stream")


@router.get("/{invoice_id}/pages/{page}/image")
def page_image(invoice_id: uuid.UUID, page: int, dpi: int = Query(110, ge=50, le=300), db: Session = Depends(get_db)):
    """PNG of one page, for showing the original next to the extracted fields."""
    inv = _get(db, invoice_id)
    if not Path(inv.file_path).is_file():
        raise HTTPException(404, "Stored file is missing.")
    if inv.file_type != "pdf":
        if page != 1:
            raise HTTPException(404, "Page not found.")
        return FileResponse(inv.file_path, media_type=mimetypes.guess_type(inv.file_path)[0] or "image/jpeg")
    try:
        doc = pdfp.open_pdf(inv.file_path)
    except InvoiceProcessingError as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        if not 1 <= page <= doc.page_count:
            raise HTTPException(404, "Page not found.")
        img, _ = pdfp.render_page(doc[page - 1], dpi)
    finally:
        doc.close()
    return Response(cv2.imencode(".png", img)[1].tobytes(), media_type="image/png")
