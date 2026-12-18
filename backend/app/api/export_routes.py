from __future__ import annotations

import io
import uuid
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.models import Invoice
from app.services import invoice_service as svc
from app.services.accuracy_service import compute as compute_accuracy
from app.services.excel_generator import write_workbook
from app.services.report_service import summarize

router = APIRouter(tags=["reports & export"])


@router.get("/reports/summary")
def purchase_summary(date_from: Optional[date] = None, date_to: Optional[date] = None,
                     include_unverified: bool = Query(False, description="by default only human-verified invoices count"),
                     db: Session = Depends(get_db)):
    """Purchases by supplier, by month and GST by rate."""
    rows = svc.select_for_report(db, None, include_unverified, date_from, date_to)
    return summarize([svc.rebuild_extracted(r) for r in rows])


@router.get("/reports/accuracy")
def extraction_accuracy(db: Session = Depends(get_db)):
    """How often the machine output matched the human-verified invoice (verified invoices only)."""
    return compute_accuracy(list(db.scalars(select(Invoice).where(Invoice.processing_status == "verified")).all()))


@router.get("/export/excel")
def export_excel(ids: Optional[list[uuid.UUID]] = Query(None, description="specific invoices; default = all verified"),
                 date_from: Optional[date] = None, date_to: Optional[date] = None,
                 include_unverified: bool = False, db: Session = Depends(get_db)):
    """Excel workbook: Invoices, Line Items, Review Flags + supplier/monthly/GST summary sheets."""
    rows = svc.select_for_report(db, ids, include_unverified, date_from, date_to)
    if not rows:
        raise HTTPException(404, "No invoices to export. Verify some invoices first, or pass include_unverified=true.")
    buf = io.BytesIO()
    write_workbook([svc.rebuild_extracted(r) for r in rows], buf)
    buf.seek(0)
    name = f"InvoiceIQ_export_{datetime.now():%Y%m%d_%H%M}.xlsx"
    return StreamingResponse(buf, headers={"Content-Disposition": f'attachment; filename="{name}"'},
                             media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
