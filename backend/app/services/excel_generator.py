"""Excel export: Invoices, Line Items and Review Flags sheets (openpyxl).

Extracted values are written as data; reconciliation columns are live
formulas so they recalculate when a user corrects a cell.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import BinaryIO, Union

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .invoice_types import ExtractedInvoice
from .report_service import UNKNOWN_SUPPLIER, summarize

FONT = "Arial"
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
RED, AMBER, GREEN = (PatternFill("solid", fgColor=c) for c in ("F8CBAD", "FFE699", "C6E0B4"))
MONEY, QTY, PCT = "#,##0.00;(#,##0.00);-", "#,##0.###", "0.##"

# (header, width, number format, value getter key)
INVOICE_COLS = [
    ("Source File", 28, None, "source_file"), ("Invoice No", 16, None, "invoice_number"),
    ("Invoice Date", 13, "DD-MMM-YYYY", "invoice_date"), ("Supplier", 28, None, "supplier_name"),
    ("Supplier GSTIN", 18, None, "supplier_gstin"), ("Customer", 26, None, "customer_name"),
    ("Customer GSTIN", 18, None, "customer_gstin"), ("Subtotal", 13, MONEY, "subtotal"),
    ("Discount", 11, MONEY, "discount_total"), ("CGST", 11, MONEY, "cgst"), ("SGST", 11, MONEY, "sgst"),
    ("IGST", 11, MONEY, "igst"), ("Total Tax", 12, MONEY, "tax_amount"),
    ("Grand Total", 13, MONEY, "grand_total"), ("Round Off", 10, MONEY, "round_off"),
    ("Total Amount", 14, MONEY, "total_amount"),
]
ITEM_COLS = [
    ("Source File", 28, None, None), ("Invoice No", 16, None, None), ("Row", 6, "0", "row"),
    ("Description", 34, None, "description"), ("HSN/SAC", 10, "@", "hsn_code"),
    ("Qty", 8, QTY, "quantity"), ("UoM", 7, None, "uom"), ("MRP", 11, MONEY, "mrp"),
    ("Unit Price", 11, MONEY, "unit_price"), ("Discount", 10, MONEY, "discount"),
    ("Taxable Value", 13, MONEY, "taxable_value"), ("Tax Rate %", 10, PCT, "tax_rate"),
    ("CGST", 10, MONEY, "cgst"), ("SGST", 10, MONEY, "sgst"), ("IGST", 10, MONEY, "igst"),
    ("Total", 12, MONEY, "total"), ("OCR Conf.", 9, "0.00", "confidence"),
]


def _literal(cell):
    """Invoice data is untrusted text: a value like '=1+1' must stay text, not become a formula."""
    if isinstance(cell.value, str) and cell.value.startswith("="):
        cell.data_type = "s"
    return cell


def _refs(invoices: list[ExtractedInvoice]) -> list[str]:
    """Short unique key per invoice (file hash prefix). Filenames are NOT unique ('invoice.pdf', 'IMG_001.jpg')."""
    seen, out = set(), []
    for n, inv in enumerate(invoices):
        ref = (inv.sha256 or f"inv{n}")[:8]
        while ref in seen:
            ref += "x"
        seen.add(ref)
        out.append(ref)
    return out


def _col(cols, header: str) -> str:
    return get_column_letter([c[0] for c in cols].index(header) + 1)


def _style_header(ws, cols) -> None:
    for i, (h, w, _, _) in enumerate(cols, 1):
        c = ws.cell(row=1, column=i, value=h)
        c.font, c.fill = Font(name=FONT, bold=True, color="FFFFFF", size=10), HEAD_FILL
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "A2"


def write_workbook(invoices: list[ExtractedInvoice], path: Union[str, Path, BinaryIO],
                   summaries: bool = True):
    wb = Workbook()
    inv_ws, item_ws = wb.active, wb.create_sheet("Line Items")
    inv_ws.title = "Invoices"
    flag_ws = wb.create_sheet("Review Flags")

    inv_cols = INVOICE_COLS + [
        ("Items Total (calc)", 15, MONEY, None), ("Items vs Total (diff)", 15, MONEY, None),
        ("Status", 13, None, None), ("Flags", 8, "0", None), ("Ref", 10, None, None)]
    item_cols = ITEM_COLS + [("Line Check (should be 0)", 14, MONEY, None), ("Ref", 10, None, None)]
    refs = _refs(invoices)
    _style_header(inv_ws, inv_cols)
    _style_header(item_ws, item_cols)
    for i, h in enumerate(["Source File", "Invoice No", "Severity", "Field", "Message"], 1):
        c = flag_ws.cell(row=1, column=i, value=h)
        c.font, c.fill = Font(name=FONT, bold=True, color="FFFFFF", size=10), HEAD_FILL
    for letter, w in zip("ABCDE", (28, 16, 11, 18, 110), strict=True):
        flag_ws.column_dimensions[letter].width = w
    flag_ws.freeze_panes = "A2"

    item_total = _col(item_cols, "Total")
    item_ref, inv_ref = _col(item_cols, "Ref"), _col(inv_cols, "Ref")
    item_taxable, item_cgst, item_sgst, item_igst = (_col(item_cols, h) for h in ("Taxable Value", "CGST", "SGST", "IGST"))
    tot_calc = _col(inv_cols, "Items Total (calc)")
    grand, total = _col(inv_cols, "Grand Total"), _col(inv_cols, "Total Amount")

    ir, jr, fr = 2, 2, 2
    for inv, ref in zip(invoices, refs, strict=True):
        for c, (_, _, fmt, key) in enumerate(INVOICE_COLS, 1):
            val = inv.source_file if key == "source_file" else inv.value(key)
            if key == "invoice_date" and val:
                val = date.fromisoformat(val)
            cell = _literal(inv_ws.cell(row=ir, column=c, value=val))
            cell.font = Font(name=FONT, size=10)
            if fmt:
                cell.number_format = fmt
            f = inv.fields.get(key) if key else None
            if f and f.value is not None and f.confidence < 0.8:   # visual cue for shaky fields
                cell.fill = AMBER
                cell.comment = Comment(f"Low OCR/extraction confidence ({f.confidence:.2f}) - verify.", "InvoiceIQ")
        c0 = len(INVOICE_COLS) + 1
        inv_ws.cell(row=ir, column=c0, value=(
            f"=IF(COUNTIF('Line Items'!${item_ref}:${item_ref},${inv_ref}{ir})=0,\"\","
            f"SUMIFS('Line Items'!${item_total}:${item_total},'Line Items'!${item_ref}:${item_ref},${inv_ref}{ir}))"))
        inv_ws.cell(row=ir, column=c0 + 1, value=(
            f"=IF({tot_calc}{ir}=\"\",\"\",IF({grand}{ir}<>\"\",ROUND({tot_calc}{ir}-{grand}{ir},2),"
            f"IF({total}{ir}<>\"\",ROUND({tot_calc}{ir}-{total}{ir},2),\"\")))"))
        status = inv_ws.cell(row=ir, column=c0 + 2, value="REVIEW" if inv.needs_review else "OK")
        status.fill = (RED if any(i.severity == "error" for i in inv.issues) else AMBER) if inv.needs_review else GREEN
        status.alignment = Alignment(horizontal="center")
        inv_ws.cell(row=ir, column=c0 + 3, value=sum(i.severity != "info" for i in inv.issues))
        inv_ws.cell(row=ir, column=c0 + 4, value=ref)
        for c in range(c0, c0 + 5):
            cell = inv_ws.cell(row=ir, column=c)
            cell.font = Font(name=FONT, size=10, bold=(c == c0 + 2))
            cell.number_format = inv_cols[c - 1][2] or "General"
        ir += 1

        for it in inv.items:
            for c, (_, _, fmt, key) in enumerate(ITEM_COLS, 1):
                val = (inv.source_file if c == 1 else inv.value("invoice_number") if c == 2 else getattr(it, key))
                cell = _literal(item_ws.cell(row=jr, column=c, value=val))
                cell.font = Font(name=FONT, size=10)
                if fmt:
                    cell.number_format = fmt
                if key == "confidence" and it.confidence < 0.8:
                    cell.fill = AMBER
            chk = item_ws.cell(row=jr, column=len(ITEM_COLS) + 1, value=(
                f"=IF(OR({item_taxable}{jr}=\"\",{item_total}{jr}=\"\"),\"\","
                f"ROUND({item_taxable}{jr}+N({item_cgst}{jr})+N({item_sgst}{jr})+N({item_igst}{jr})-{item_total}{jr},2))"))
            chk.number_format, chk.font = MONEY, Font(name=FONT, size=10)
            item_ws.cell(row=jr, column=len(ITEM_COLS) + 2, value=ref).font = Font(name=FONT, size=10, color="808080")
            jr += 1

        for iss in inv.issues:
            row = [inv.source_file, inv.value("invoice_number"), iss.severity.upper(), iss.field, iss.message]
            for c, v in enumerate(row, 1):
                cell = _literal(flag_ws.cell(row=fr, column=c, value=v))
                cell.font = Font(name=FONT, size=10)
                if c == 3:
                    cell.fill = {"ERROR": RED, "WARNING": AMBER}.get(v, PatternFill())
            fr += 1

    inv_ws.cell(row=1, column=len(inv_cols)).comment = Comment(
        "Unique key of this invoice file. The formulas use it to match Line Items rows (filenames can repeat).", "InvoiceIQ")
    inv_ws.cell(row=1, column=len(INVOICE_COLS) + 1).comment = Comment(
        "Formula: sum of 'Total' in the Line Items sheet for this Source File.", "InvoiceIQ")
    inv_ws.cell(row=1, column=len(INVOICE_COLS) + 2).comment = Comment(
        "Formula: Items Total minus Grand Total (or Total Amount if no Grand Total). Near 0 means the lines add up (a non-zero value is expected when a line Amount is pre-tax).", "InvoiceIQ")
    for ws, ncols, last in ((inv_ws, len(inv_cols), ir - 1), (item_ws, len(item_cols), jr - 1)):
        ws.auto_filter.ref = f"A1:{get_column_letter(ncols)}{max(last, 1)}"
    if fr > 2:
        flag_ws.auto_filter.ref = f"A1:E{fr - 1}"

    if summaries:
        _add_summary_sheets(wb, invoices, inv_cols, item_cols)

    if isinstance(path, (str, Path)):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def _simple_header(ws, headers, widths) -> None:
    for i, (h, w) in enumerate(zip(headers, widths, strict=True), 1):
        c = ws.cell(row=1, column=i, value=h)
        c.font, c.fill = Font(name=FONT, bold=True, color="FFFFFF", size=10), HEAD_FILL
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"


def _add_summary_sheets(wb, invoices, inv_cols, item_cols) -> None:
    """Supplier / monthly / GST-rate summaries as live formulas over the data sheets."""
    s = summarize(invoices)
    I = lambda h: f"Invoices!${_col(inv_cols, h)}:${_col(inv_cols, h)}"            # noqa: E731
    L = lambda h: f"'Line Items'!${_col(item_cols, h)}:${_col(item_cols, h)}"        # noqa: E731
    font = Font(name=FONT, size=10)
    bold = Font(name=FONT, size=10, bold=True)

    def put(ws, r, c, v, fmt=None, f=font, text=False):
        cell = ws.cell(row=r, column=c, value=v)
        if text:
            _literal(cell)
        cell.font = f
        if fmt:
            cell.number_format = fmt
        return cell

    def total_row(ws, last, cols):
        put(ws, last + 1, 1, "Total", f=bold)
        for c, fmt in cols:
            L_ = get_column_letter(c)
            put(ws, last + 1, c, f"=SUM({L_}2:{L_}{last})", fmt, bold)

    # --- by supplier (matched on the Supplier name text, case-insensitive) ---
    ws = wb.create_sheet("Supplier Summary")
    _simple_header(ws, ["Supplier", "Invoices", "Subtotal", "Total Tax", "Total Amount"], [34, 10, 15, 15, 16])
    for r, row in enumerate(s["by_supplier"], 2):
        put(ws, r, 1, row["supplier"], text=True)
        if row["supplier"] == UNKNOWN_SUPPLIER:
            for c, k in ((2, "invoices"), (3, "subtotal"), (4, "tax"), (5, "total")):
                put(ws, r, c, row[k], MONEY if c > 2 else "0")
            ws.cell(row=r, column=1).comment = Comment("Invoices with no supplier name: values fixed at export time.", "InvoiceIQ")
        else:
            put(ws, r, 2, f"=COUNTIF({I('Supplier')},$A{r})", "0")
            for c, h in ((3, "Subtotal"), (4, "Total Tax"), (5, "Total Amount")):
                put(ws, r, c, f"=SUMIFS({I(h)},{I('Supplier')},$A{r})", MONEY)
    last = len(s["by_supplier"]) + 1
    total_row(ws, last, [(2, "0"), (3, MONEY), (4, MONEY), (5, MONEY)])

    # --- by month ---
    ws = wb.create_sheet("Monthly Summary")
    _simple_header(ws, ["Month", "Invoices", "Subtotal", "Total Tax", "Total Amount"], [14, 10, 15, 15, 16])
    d = I("Invoice Date")
    for r, row in enumerate(s["by_month"], 2):
        y, m = map(int, row["month"].split("-"))
        put(ws, r, 1, date(y, m, 1), "MMM-YYYY")
        crit = f'{d},">="&$A{r},{d},"<"&EDATE($A{r},1)'
        put(ws, r, 2, f"=COUNTIFS({crit})", "0")
        for c, h in ((3, "Subtotal"), (4, "Total Tax"), (5, "Total Amount")):
            put(ws, r, c, f"=SUMIFS({I(h)},{crit})", MONEY)
    last = len(s["by_month"]) + 1
    total_row(ws, last, [(2, "0"), (3, MONEY), (4, MONEY), (5, MONEY)])
    if s["undated_invoices"]:
        put(ws, last + 3, 1, f"{s['undated_invoices']} invoice(s) have no date and are not included above.")

    # --- GST by rate (from line items) ---
    ws = wb.create_sheet("GST by Rate")
    _simple_header(ws, ["GST Rate %", "Taxable Value", "CGST", "SGST", "IGST", "Total Tax"], [12, 16, 14, 14, 14, 14])
    for r, row in enumerate(s["gst_by_rate"], 2):
        known = row["rate"] is not None
        put(ws, r, 1, row["rate"] if known else "(rate not read)", PCT)
        for c, (h, k) in enumerate((("Taxable Value", "taxable"), ("CGST", "cgst"), ("SGST", "sgst"), ("IGST", "igst")), 2):
            put(ws, r, c, f"=SUMIFS({L(h)},{L('Tax Rate %')},$A{r})" if known else row[k], MONEY)
        put(ws, r, 6, f"=SUM(C{r}:E{r})", MONEY)
        if not known:
            ws.cell(row=r, column=1).comment = Comment("Line items whose tax rate could not be read: values fixed at export time.", "InvoiceIQ")
    last = len(s["gst_by_rate"]) + 1
    total_row(ws, last, [(c, MONEY) for c in range(2, 7)])
