"""Arithmetic / sanity checks and the needs_review decision (Phase 5 basics)."""
from __future__ import annotations

import re
from datetime import date, timedelta

from .invoice_types import ExtractedInvoice, Issue
from .ocr_types import DocumentResult
from .text_utils import GSTIN_RX, gstin_checksum_ok

ROUNDING_TOL = 0.51      # invoices commonly round to the nearest rupee
LINE_TOL = 0.06          # per-line arithmetic should match to the paisa
LOW_CONF = 0.80
MIN_LONG_SIDE_PX = 1000  # below this the source image is too small for reliable OCR
REQUIRED = ["invoice_date", "supplier_name", "total_amount"]       # missing => error (blocks verification)


def _close(a, b, tol=ROUNDING_TOL) -> bool:
    return abs(a - b) <= tol


def validate(inv: ExtractedInvoice, doc: DocumentResult) -> None:
    issues: list[Issue] = inv.issues
    add = lambda sev, fld, msg: issues.append(Issue(sev, fld, msg))
    v = inv.value
    f = inv.fields

    # --- source quality --------------------------------------------------
    for p in doc.pages:
        for step in p.preprocessing:
            m = re.match(r"upscale x([\d.]+)", step)
            if m:
                factor = float(m.group(1))
                w, h = round(p.width / factor), round(p.height / factor)
                if max(w, h) < MIN_LONG_SIDE_PX:
                    dpi = max(w, h) / 11.7
                    add("warning", "document",
                        f"Page {p.page}: source image is only {w}x{h} px (about {dpi:.0f} DPI for an A4 page). "
                        "OCR will be unreliable - rescan/photograph at 150+ DPI (about 1200 px wide).")
    for w in doc.warnings:
        add("warning", "document", w)

    # --- required / confidence -------------------------------------------
    for name in REQUIRED:
        if v(name) is None:
            add("error", name, "Not found.")
    if v("invoice_number") is None:      # many receipts / cash bills simply have none: warn, don't block
        add("warning", "invoice_number", "Not found. Add it if the document has one (needed to detect duplicates).")
    if v("customer_name") is None:       # retail receipts rarely name the buyer
        add("info", "customer_name", "No customer/buyer name found.")
    for name, fld in f.items():
        if fld.value is not None and fld.confidence < LOW_CONF:
            add("warning", name, f"Low confidence ({fld.confidence:.2f}); please verify.")

    # --- GSTIN / date -----------------------------------------------------
    for name in ("supplier_gstin", "customer_gstin"):
        g = v(name)
        if g:
            if not GSTIN_RX.fullmatch(g):
                add("warning", name, f"'{g}' is not a valid GSTIN format (likely an OCR error).")
            elif not gstin_checksum_ok(g):
                add("warning", name, f"{g} fails the GSTIN checksum (OCR error or an invalid number).")
    if v("supplier_gstin") is None:
        add("info", "supplier_gstin", "No supplier GSTIN found.")
    d = v("invoice_date")
    if d and date.fromisoformat(d) > date.today() + timedelta(days=1):
        add("warning", "invoice_date", f"Invoice date {d} is in the future.")

    # --- line items ---------------------------------------------------------
    if not inv.items:
        add("warning", "items", "No line items found. Add them manually if you need them.")
    for it in inv.items:
        tag = f"items[{it.row}]"
        taxes = [x for x in (it.cgst, it.sgst, it.igst) if x is not None]
        if it.taxable_value is not None and it.total is not None and (taxes or it.tax_rate is not None):
            tax = sum(taxes) if taxes else it.taxable_value * it.tax_rate / 100
            if not _close(it.taxable_value + tax, it.total):
                add("warning", tag, f"taxable {it.taxable_value} + tax {tax:.2f} != total {it.total}.")
        if it.taxable_value is not None and it.tax_rate is not None and taxes and "tax_rate" not in it.derived:
            if not _close(sum(taxes), it.taxable_value * it.tax_rate / 100, LINE_TOL + 0.01 * sum(taxes)):
                add("warning", tag, f"tax amounts {sum(taxes):.2f} do not match {it.tax_rate}% of taxable {it.taxable_value}.")
        if it.quantity is not None and it.unit_price is not None and it.taxable_value is not None:
            gross = it.quantity * it.unit_price
            if not (_close(gross, it.taxable_value) or _close(gross - (it.discount or 0), it.taxable_value)):
                add("warning", tag, f"qty {it.quantity} x rate {it.unit_price} = {gross:.2f}, taxable shows {it.taxable_value}.")
        if it.confidence < LOW_CONF:
            add("warning", tag, f"Low OCR confidence ({it.confidence:.2f}).")
        if (it.quantity is not None and it.unit_price is not None and it.total is not None
                and it.taxable_value is None):               # receipts: price x qty = amount (a discount may reduce it)
            gross = it.quantity * it.unit_price
            if not (_close(gross, it.total, LINE_TOL) or _close(gross - (it.discount or 0), it.total, LINE_TOL)):
                add("warning", tag, f"qty {it.quantity:g} x price {it.unit_price:g} = {gross:.2f}, but the amount is {it.total}.")
        for n in it.notes:
            kind, _, val = n.partition(":")
            if kind == "decimal_guess":
                add("warning", tag, f"The decimal point was missing in the scan; read as {val}. Please check.")
            elif kind == "amount_missing":
                add("info", tag, "No amount printed for this item (free item or unread).")
            else:
                add("warning", tag, f"Could not read cell ({n}).")

    # --- document-level arithmetic ---------------------------------------
    sub, tax, disc = v("subtotal"), v("tax_amount"), v("discount_total")
    grand, rnd, total = v("grand_total"), v("round_off"), v("total_amount")
    tv = [i.taxable_value for i in inv.items if i.taxable_value is not None]
    lt = [i.total for i in inv.items if i.total is not None]
    if sub is not None and tv and len(tv) == len(inv.items) and not _close(sum(tv), sub, 1.0):
        add("warning", "subtotal", f"Line taxable values sum to {sum(tv):.2f} but subtotal is {sub}.")
    refs = [x for x in (grand, total, sub) if x is not None]   # a line 'Amount' may be pre-tax
    if refs and lt and len(lt) == len(inv.items) and not any(_close(sum(lt), r, 1.0) for r in refs):
        add("warning", "total_amount", f"Line totals sum to {sum(lt):.2f} but invoice shows {', '.join(str(r) for r in refs)}.")
    if sub is not None and tax is not None and grand is not None:
        if not (_close(sub + tax, grand) or (disc and _close(sub - disc + tax, grand))):
            add("warning", "grand_total", f"subtotal {sub} + tax {tax} does not equal grand total {grand}.")
    if grand is not None and rnd is not None and total is not None and not _close(grand + rnd, total, 0.02):
        add("warning", "total_amount", f"grand total {grand} + round-off {rnd} != total {total}.")
    parts = [v(n) for n in ("cgst", "sgst", "igst") if v(n) is not None]
    if parts and tax is not None and not _close(sum(parts), tax, 0.06):
        add("warning", "tax_amount", f"CGST+SGST+IGST = {sum(parts):.2f} but tax amount is {tax}.")
    if v("cgst") is not None and v("sgst") is not None and not _close(v("cgst"), v("sgst"), 0.06):
        add("warning", "sgst", f"CGST ({v('cgst')}) and SGST ({v('sgst')}) differ; they are normally equal.")

    inv.needs_review = any(i.severity in ("error", "warning") for i in issues)
