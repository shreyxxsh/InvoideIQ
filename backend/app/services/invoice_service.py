"""Persistence helpers: extraction -> DB rows, DB rows -> extraction objects,
duplicate detection, human corrections and verification."""
from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ExtractionLog, FieldCorrection, Invoice, InvoiceItem
from app.services.invoice_types import (FIELD_NAMES, ITEM_FIELDS, MONEY_FIELDS, ExtractedInvoice, Field,
                                        Issue, LineItem)
from app.services.ocr_types import DocumentResult
from app.services.validator import validate

ITEM_DECIMALS = {"quantity", "mrp", "unit_price", "discount", "taxable_value", "tax_rate", "cgst", "sgst", "igst", "total"}
NON_FINAL = ("processing", "failed")


# ---- value coercion -----------------------------------------------------------
def _dec(v) -> Optional[Decimal]:
    return None if v is None else Decimal(str(round(float(v), 4)))


def coerce(name: str, v):
    if v is None:
        return None
    if name in MONEY_FIELDS:
        return Decimal(str(round(float(v), 2)))
    if name == "invoice_date":
        return v if isinstance(v, date) else date.fromisoformat(str(v))
    s = str(v).strip()
    if not s:
        return None
    return s.upper().replace(" ", "") if name.endswith("gstin") else s


def _out(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, date):
        return v.isoformat()
    return v


# ---- extraction -> DB ----------------------------------------------------------
def apply_extraction(db: Session, inv: Invoice, doc: DocumentResult, ext: ExtractedInvoice) -> None:
    ext.source_file = inv.source_file
    for name in FIELD_NAMES:
        setattr(inv, name, coerce(name, ext.value(name)))
    inv.field_meta = {n: {"confidence": f.confidence, "method": f.method, "page": f.page, "bbox": f.bbox, "raw": f.raw}
                      for n, f in ext.fields.items() if f.value is not None}
    inv.issues = [asdict(i) for i in ext.issues]
    inv.original_extraction = ext.to_dict()
    inv.file_type, inv.page_count, inv.error_message = doc.file_type, doc.num_pages, None
    inv.verified_at = None
    inv.items = [InvoiceItem(row_no=it.row, confidence=it.confidence, derived=list(it.derived),
                             **{f: (_dec(getattr(it, f)) if f in ITEM_DECIMALS else getattr(it, f)) for f in ITEM_FIELDS})
                 for it in ext.items]
    methods = {p.method for p in doc.pages}
    confs = [p.avg_confidence for p in doc.pages if p.avg_confidence is not None]
    db.add(ExtractionLog(
        invoice=inv, raw_text=doc.full_text, ocr_engine=doc.ocr_engine, processing_time=doc.processing_time_s,
        extraction_method=methods.pop() if len(methods) == 1 else "mixed",
        confidence_score=round(sum(confs) / len(confs), 4) if confs else None,
        pages_meta=[{"page": p.page, "method": p.method, "width": p.width, "height": p.height, "dpi": p.dpi,
                     "avg_confidence": p.avg_confidence, "preprocessing": p.preprocessing} for p in doc.pages]))
    refresh_status(db, inv)


# ---- DB -> extraction objects -----------------------------------------------------
def rebuild_extracted(inv: Invoice) -> ExtractedInvoice:
    meta = inv.field_meta or {}
    fields = {}
    for n in FIELD_NAMES:
        v = _out(getattr(inv, n))
        m = meta.get(n, {})
        fields[n] = Field(value=v, raw=m.get("raw"), confidence=m.get("confidence", 1.0 if v is not None else 0.0),
                          method=m.get("method", ""), page=m.get("page"), bbox=m.get("bbox")) if v is not None else Field()
    items = [LineItem(row=i.row_no, description=i.description, hsn_code=i.hsn_code, uom=i.uom,
                      confidence=i.confidence if i.confidence is not None else 1.0, derived=list(i.derived or []),
                      **{f: _out(getattr(i, f)) for f in ITEM_FIELDS if f not in ("description", "hsn_code", "uom")})
             for i in inv.items]
    return ExtractedInvoice(source_file=inv.source_file, sha256=inv.file_sha256, extractor_version="db",
                            fields=fields, items=items,
                            issues=[Issue(**i) for i in (inv.issues or [])],
                            needs_review=inv.processing_status == "needs_review")


def revalidate(inv: Invoice) -> None:
    """Re-run arithmetic checks on the stored (possibly user-edited) data."""
    ext = rebuild_extracted(inv)
    ext.issues = []
    stub = DocumentResult(source_file=inv.source_file, file_type=inv.file_type or "", sha256=inv.file_sha256,
                          num_pages=0, pages=[], full_text="", processing_time_s=0, created_at="")
    validate(ext, stub)
    kept = [i for i in (inv.issues or []) if i.get("field") == "document"]   # source-quality warnings persist
    inv.issues = kept + [asdict(i) for i in ext.issues]


# ---- duplicates / status -------------------------------------------------------------
def _norm(s: Optional[str]) -> str:
    return "".join(c for c in (s or "").lower() if c.isalnum())


def find_logical_duplicate(db: Session, inv: Invoice) -> Optional[Invoice]:
    """Same invoice number from the same supplier, uploaded earlier."""
    if not inv.invoice_number:
        return None
    cands = db.scalars(select(Invoice).where(
        Invoice.id != inv.id, Invoice.invoice_number == inv.invoice_number,
        Invoice.processing_status.notin_(("processing", "failed"))).order_by(Invoice.created_at)).all()
    for c in cands:
        if inv.supplier_gstin and c.supplier_gstin:
            same = inv.supplier_gstin == c.supplier_gstin
        elif _norm(inv.supplier_name) and _norm(c.supplier_name):
            same = _norm(inv.supplier_name) == _norm(c.supplier_name)
        else:
            same = inv.total_amount is not None and inv.total_amount == c.total_amount
        if same and c.created_at.replace(tzinfo=None) <= inv.created_at.replace(tzinfo=None):
            return c   # only the later upload is the duplicate
    return None


def refresh_status(db: Session, inv: Invoice) -> None:
    """Recompute duplicate flag + needs_review/ready from the current issues."""
    issues = [i for i in (inv.issues or []) if i.get("field") != "duplicate"]
    dup = find_logical_duplicate(db, inv)
    inv.duplicate_of_id = dup.id if dup else None
    if dup:
        issues.append({"severity": "warning", "field": "duplicate",
                       "message": f"Possible duplicate of '{dup.source_file}' (invoice {dup.invoice_number}, "
                                  f"uploaded {dup.created_at:%d-%b-%Y})."})
    inv.issues = issues
    inv.processing_status = ("needs_review" if any(i["severity"] in ("error", "warning") for i in issues) else "ready")


# ---- human corrections ------------------------------------------------------------------
def update_invoice(db: Session, inv: Invoice, data: dict) -> None:
    items_in = data.pop("items", None)
    meta = dict(inv.field_meta or {})
    for name, raw in data.items():
        new, old = coerce(name, raw), getattr(inv, name)
        if _out(new) == _out(old):
            continue
        db.add(FieldCorrection(invoice=inv, field=name, old_value=None if old is None else str(_out(old)),
                               new_value=None if new is None else str(_out(new)),
                               original_confidence=(meta.get(name) or {}).get("confidence")))
        setattr(inv, name, new)
        meta[name] = {"confidence": 1.0, "method": "user", "page": None, "bbox": None, "raw": None}
    inv.field_meta = meta

    if items_in is not None:
        old_items = list(inv.items)
        new_items = []
        for n, row in enumerate(items_in, 1):
            vals = {f: (_dec(row.get(f)) if f in ITEM_DECIMALS else (row.get(f) or None)) for f in ITEM_FIELDS}
            if n <= len(old_items):
                for f in ITEM_FIELDS:
                    if _out(vals[f]) != _out(getattr(old_items[n - 1], f)):
                        db.add(FieldCorrection(invoice=inv, field=f"items[{n}].{f}",
                                               old_value=None if getattr(old_items[n - 1], f) is None else str(_out(getattr(old_items[n - 1], f))),
                                               new_value=None if vals[f] is None else str(_out(vals[f])),
                                               original_confidence=old_items[n - 1].confidence))
            else:
                db.add(FieldCorrection(invoice=inv, field=f"items[{n}]", old_value=None, new_value="<row added>"))
            new_items.append(InvoiceItem(row_no=n, confidence=1.0, derived=[], **vals))
        for n in range(len(items_in) + 1, len(old_items) + 1):
            db.add(FieldCorrection(invoice=inv, field=f"items[{n}]", old_value="<row removed>", new_value=None))
        inv.items = new_items

    inv.verified_at = None            # any edit requires re-verification
    revalidate(inv)
    refresh_status(db, inv)


def verify_invoice(inv: Invoice, force: bool = False) -> Optional[str]:
    """Human sign-off. Returns None on success, otherwise the reason it was refused.

    Blocked (unless forced) while required fields are missing, and for suspected
    duplicates - a verified duplicate would be counted twice in reports."""
    if inv.processing_status in NON_FINAL:
        return f"Invoice is '{inv.processing_status}' and cannot be verified."
    if not force:
        missing = [i["field"] for i in (inv.issues or []) if i["severity"] == "error"]
        if missing:
            return f"Required data is missing ({', '.join(missing)}). Fix it, or use force=true."
        if inv.duplicate_of_id is not None:
            return ("This looks like a duplicate of another invoice (see duplicate_of_id); verifying it would "
                    "count it twice in reports. Delete it, or use force=true if it is a genuinely different invoice.")
    inv.processing_status = "verified"
    inv.verified_at = datetime.now(timezone.utc)
    return None


def select_for_report(db: Session, ids=None, include_unverified=False, date_from=None, date_to=None) -> list[Invoice]:
    q = select(Invoice).where(Invoice.processing_status.notin_(NON_FINAL))
    if ids:
        q = q.where(Invoice.id.in_(ids))
    elif not include_unverified:
        q = q.where(Invoice.processing_status == "verified")
    if date_from:
        q = q.where(Invoice.invoice_date >= date_from)
    if date_to:
        q = q.where(Invoice.invoice_date <= date_to)
    return list(db.scalars(q.order_by(Invoice.invoice_date, Invoice.created_at)).all())
