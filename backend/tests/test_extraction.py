import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.data_extractor import extract_invoice, load_document_result
from app.services.excel_generator import write_workbook
from app.services.ocr_types import DocumentResult, PageResult, TextLine
from app.services.text_utils import (gstin_checksum_ok, parse_amount, parse_date,
                                     restore_spaces)

FIX = Path(__file__).parent / "fixtures"


def doc_from(cells, w=1654, h=2339, name="test.pdf"):
    lines = [TextLine(t, [x0, y0, x1, y1], 0.97) for t, x0, y0, x1, y1 in cells]
    page = PageResult(page=1, method="ocr", width=w, height=h, dpi=200, text="", lines=lines)
    return DocumentResult(source_file=name, file_type="pdf", sha256="x", num_pages=1,
                          pages=[page], full_text="", processing_time_s=0, created_at="")


# ---- unit helpers ------------------------------------------------------------
def test_parsers():
    assert parse_amount("₹ 1,234.50") == 1234.5 and parse_amount("Rs. 4900/-") == 4900
    assert parse_amount("(12.00)") == -12 and parse_amount("-") is None and parse_amount("GST") is None
    assert parse_date("06-02-2026")[0].isoformat() == "2026-02-06"       # day-first
    assert parse_date("15 Dec 2026")[0].isoformat() == "2026-12-15"
    assert parse_date("Dec 5, 2026")[0].isoformat() == "2026-12-05"
    assert parse_date("31-02-2026")[0] is None                            # impossible date


def test_gstin_checksum():
    assert gstin_checksum_ok("27AAPFU0939F1ZV")          # published example GSTIN
    assert not gstin_checksum_ok("27AAPFU0939F1ZX")      # one char off
    assert not gstin_checksum_ok("07AAAAA0000A1Z5")      # template dummy


def test_restore_spaces_is_conservative():
    assert restore_spaces("GreenMartTraders") == "Green Mart Traders"
    assert restore_spaces("iPhone McDonald a@bCdef.com") == "iPhone McDonald a@bCdef.com"


# ---- real OCR fixtures -------------------------------------------------------
@pytest.fixture(scope="module")
def greenmart():
    return extract_invoice(load_document_result(FIX / "greenmart_rapidocr.json"))


def test_greenmart_header_fields(greenmart):
    v = greenmart.value
    assert v("invoice_number") == "GM-2026-204" and v("invoice_date") == "2026-02-06"
    assert v("supplier_name") == "Green Mart Traders" and v("customer_name") == "M/s Sunrise Grocery"
    assert v("supplier_gstin") == "07AAAAA0000A1Z5" and v("customer_gstin") == "07BBBBB1111B1Z1"


def test_greenmart_totals(greenmart):
    v = greenmart.value
    assert (v("subtotal"), v("discount_total"), v("tax_amount")) == (1135.0, 35.0, 131.5)
    assert (v("grand_total"), v("round_off"), v("total_amount")) == (1266.5, 0.5, 1267.0)
    assert v("cgst") == v("sgst") == 65.75 and greenmart.fields["cgst"].method == "derived"


def test_greenmart_items(greenmart):
    it = greenmart.items
    assert [i.description for i in it] == ["Toor Dal 1kg", "Hair Oil 500ml", "Turmeric Powder 200g", "Soft Drink 1L"]
    assert [i.hsn_code for i in it] == ["0713", "3305", "0910", "2202"]     # leading zeros kept
    assert [i.tax_rate for i in it] == [5, 18, 5, 18]                       # needs 'GST' + '%' header merge
    assert [i.total for i in it] == [367.5, 354.0, 220.5, 324.5]
    assert it[0].taxable_value == 350 and it[0].cgst == 8.75 and it[0].discount == 10


def test_greenmart_arithmetic_is_clean(greenmart):
    # only the (dummy) GSTIN checksum warnings are expected
    assert {i.field for i in greenmart.issues} == {"supplier_gstin", "customer_gstin"}


def test_spaced_engines_are_never_respaced():
    """PaddleOCR keeps correct spacing: 'GreenMart Traders' must not become 'Green Mart Traders'."""
    d = load_document_result(FIX / "greenmart_rapidocr.json")
    d.ocr_engine = "paddleocr"
    for l in d.pages[0].lines:
        if l.text == "GreenMartTraders":
            l.text = "GreenMart Traders"
    assert extract_invoice(d).value("supplier_name") == "GreenMart Traders"


def test_space_dropping_ocr_vs_spaced_ocr_give_same_result():
    d = load_document_result(FIX / "greenmart_rapidocr.json")
    for p in d.pages:
        for l in p.lines:
            l.text = restore_spaces(l.text)
    a, b = extract_invoice(d), extract_invoice(load_document_result(FIX / "greenmart_rapidocr.json"))
    assert [i.total for i in a.items] == [i.total for i in b.items]
    assert a.value("total_amount") == b.value("total_amount") and a.value("invoice_number") == b.value("invoice_number")


def test_lowres_scan_is_flagged_not_hallucinated():
    inv = extract_invoice(load_document_result(FIX / "electronics_mart_lowres_rapidocr.json"))
    assert inv.needs_review and inv.items == []
    assert inv.value("invoice_number") is None and inv.value("total_amount") is None
    assert any("DPI" in i.message for i in inv.issues)


# ---- hand-built layouts -------------------------------------------------------
def test_table_continuation_merged_cells_and_qty_units():
    H, y = [("Sr", 100, 140), ("Description of Goods", 160, 560), ("HSN", 600, 700),
            ("Qty", 740, 800), ("Rate", 840, 940), ("Amount", 980, 1100)], 600
    cells = [(t, a, y, b, y + 30) for t, a, b in H]
    cells += [("1", 100, 650, 110, 680), ("Steel Bolts M8", 160, 650, 420, 680), ("7318", 610, 650, 690, 680),
              ("10 Nos", 740, 650, 810, 680), ("12.50", 850, 650, 930, 680), ("125.00", 990, 650, 1090, 680),
              ("2", 100, 700, 110, 730), ("Industrial Safety Gloves", 160, 700, 480, 730), ("6116", 610, 700, 690, 730),
              ("5 Pairs", 740, 700, 810, 730), ("80.00", 850, 700, 930, 730), ("400.00", 990, 700, 1090, 730),
              ("heavy duty, size L", 160, 735, 440, 765),
              ("3", 100, 790, 110, 820), ("Cable Ties", 160, 790, 330, 820), ("3926", 610, 790, 690, 820),
              ("100 2.00 200.00", 740, 790, 1090, 820),
              ("Total", 160, 860, 230, 890), ("725.00", 990, 860, 1090, 890)]
    items = extract_invoice(doc_from(cells)).items
    assert len(items) == 3
    assert items[0].quantity == 10 and items[0].uom == "Nos" and items[0].total == 125
    assert items[1].description == "Industrial Safety Gloves heavy duty, size L" and items[1].uom == "Pairs"
    assert (items[2].quantity, items[2].unit_price, items[2].total) == (100, 2.0, 200.0)


def test_rate_percent_columns_and_label_neighbors():
    cols = [("Item", 100, 500), ("HSN/SAC", 520, 640), ("Qty", 660, 710), ("Rate", 730, 850),
            ("CGST%", 870, 950), ("SGST%", 970, 1050), ("IGST%", 1070, 1150), ("Total", 1170, 1290)]
    cells = [(t, a, 600, b, 630) for t, a, b in cols]
    cells += [("Apple iPhone 15 Pro Max 512GB", 100, 650, 480, 680), ("851713", 525, 650, 635, 680),
              ("1", 665, 650, 680, 680), ("4,900.00", 735, 650, 845, 680), ("9.00", 875, 650, 940, 680),
              ("9.00", 975, 650, 1040, 680), ("0.00", 1075, 650, 1140, 680), ("4,900.00", 1175, 650, 1285, 680)]
    cells += [("Invoice No.", 100, 100, 250, 130), ("INV/24-25/0091", 300, 100, 520, 130),
              ("Invoice Date", 100, 140, 250, 170), ("05-01-2026", 300, 140, 440, 170),
              ("Details of Receiver (Billed to)", 100, 200, 520, 230), ("Name", 100, 240, 160, 265),
              ("KEVAL", 180, 240, 260, 265), ("Total Amount", 700, 800, 900, 830), ("4,900.00", 950, 800, 1100, 830)]
    inv = extract_invoice(doc_from(cells))
    it = inv.items[0]
    assert it.tax_rate == 18.0 and "tax_rate" in it.derived and it.total == 4900 and it.quantity == 1
    assert inv.value("invoice_number") == "INV/24-25/0091" and inv.value("invoice_date") == "2026-01-05"
    assert inv.value("customer_name") == "KEVAL" and inv.value("total_amount") == 4900


# ---- Excel ----------------------------------------------------------------------
def test_excel_export(tmp_path, greenmart):
    path = write_workbook([greenmart], tmp_path / "out.xlsx")
    wb = load_workbook(path)
    assert wb.sheetnames == ["Invoices", "Line Items", "Review Flags", "Supplier Summary", "Monthly Summary", "GST by Rate"]
    inv, items = wb["Invoices"], wb["Line Items"]
    hdr = [c.value for c in inv[1]]
    row = dict(zip(hdr, [c.value for c in inv[2]], strict=False))
    assert row["Invoice No"] == "GM-2026-204" and row["Total Amount"] == 1267
    assert str(row["Items Total (calc)"]).startswith("=") and items.max_row == 5
    assert items["E2"].value == "0713"                                      # HSN stays text
