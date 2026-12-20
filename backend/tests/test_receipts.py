"""Regression tests from the receipt review (thermal receipts / cash bills, SROIE-style).

The fixtures are real PaddleOCR outputs of six public SROIE receipts, produced with the OLD preprocessing
(so they still contain dropped decimal points like '66 15'). They guard against regressions; they are the
receipts the fixes were built on, so they say nothing about accuracy on new documents - see tools/evaluate_sroie.py.
"""
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services import image_processor as imgp
from app.services.data_extractor import extract_invoice, load_document_result
from app.services.ocr_types import DocumentResult, PageResult, TextLine
from app.services.text_utils import has_dropped_decimal, parse_amount, parse_date

FIX = Path(__file__).parent / "fixtures" / "receipts"
EXPECTED = json.loads((FIX / "expected.json").read_text())
norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())            # noqa: E731


def doc_from(cells, w=1000, h=1400):
    lines = [TextLine(t, [x0, y0, x1, y1], 0.97) for t, x0, y0, x1, y1 in cells]
    page = PageResult(page=1, method="ocr", width=w, height=h, dpi=200, text="", lines=lines)
    return DocumentResult(source_file="t.jpg", file_type="image", sha256="x", num_pages=1, pages=[page],
                          full_text="", processing_time_s=0, created_at="")


def stack(*texts, x0=40, y0=100, step=60):
    """Left-aligned single-cell rows, top to bottom."""
    return [(t, x0, y0 + i * step, x0 + 10 * len(t) + 20, y0 + i * step + 30) for i, t in enumerate(texts)]


# ---- the six real receipts --------------------------------------------------------------------------------
@pytest.mark.parametrize("rid", sorted(EXPECTED))
def test_real_receipt_fields_and_items(rid):
    exp = EXPECTED[rid]
    inv = extract_invoice(load_document_result(FIX / "paddle" / f"{rid}.json"))
    v = inv.value
    assert norm(v("supplier_name")) == norm(exp["supplier"])
    assert v("invoice_date") == exp["date"]
    assert v("invoice_number") == exp["invoice"]
    assert v("total_amount") == pytest.approx(exp["total"], abs=0.005)
    got = [(norm(i.description), i.quantity, i.total) for i in inv.items]
    assert len(got) == len(exp["items"])
    for (gd, gq, gt), (wd, wq, wt) in zip(got, exp["items"], strict=True):
        assert norm(wd) in gd
        assert (gq is None and wq is None) or gq == pytest.approx(wq)
        assert (gt is None and wt is None) or gt == pytest.approx(wt, abs=0.005)


def test_guessed_decimals_are_flagged_for_review():
    inv = extract_invoice(load_document_result(FIX / "paddle" / "X51005444046.json"))     # 'Total  66 15'
    assert inv.value("total_amount") == pytest.approx(66.15)
    assert inv.fields["total_amount"].confidence < 0.8
    assert any("decimal point" in i.message for i in inv.issues)


def test_missing_invoice_number_does_not_block_verification():
    inv = extract_invoice(load_document_result(FIX / "paddle" / "X00016469619.json"))     # receipt without a number
    assert inv.value("invoice_number") is None
    assert not any(i.severity == "error" for i in inv.issues)


# ---- '#' and other invoice-number labels --------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Invoice # 12345", "12345"), ("Invoice #: ABC-77", "ABC-77"), ("Invoice#4521", "4521"), ("INV# 003281900229170", "003281900229170"),
    ("Inv #: 2026/117", "2026/117"), ("Invoice No: GM-2026-204", "GM-2026-204"), ("Invoice No.:CS67832", "CS67832"),
    ("Involce No.: CS67832", "CS67832"), ("Tax Invoice:  DSP05201803250022", "DSP05201803250022"), ("CB#:87870", "87870"),
    ("Bill No. 55", "55"), ("Receipt # R-8890", "R-8890"), ("Doc No: D-9", "D-9"),
])
def test_invoice_number_labels(text, expected):
    assert extract_invoice(doc_from(stack(text))).value("invoice_number") == expected


def test_order_number_and_dates_are_not_invoice_numbers():
    assert extract_invoice(doc_from(stack("ORD#50", "Invoice Date: 15/12/2026", "Invoice 15/12/2026"))).value("invoice_number") is None


def test_number_in_separate_cell_after_hash_label():
    cells = [("Invoice #", 40, 100, 200, 130), ("INV-2026-9", 260, 100, 460, 130)]
    assert extract_invoice(doc_from(cells)).value("invoice_number") == "INV-2026-9"


# ---- dates --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,iso", [
    ("25/12/20188:13:39PM", "2018-12-25"), ("22/12/201714:03", "2017-12-22"), ("01/03/1819:14", "2018-03-01"),
    ("ORD#50 -REG #19- 18/01/2018 10:27:03", "2018-01-18"), ("25MAY201710:20", "2017-05-25"), ("27032018", None),
])
def test_dates_with_time_glued_on(text, iso):
    assert (lambda d: d.isoformat() if d else None)(parse_date(text)[0]) == iso
    if iso is None:
        assert parse_date(text, compact=True)[0].isoformat() == "2018-03-27"


def test_implausible_years_are_rejected():
    assert parse_date("1709-05-20")[0] is None and parse_date("12/03/2032")[0] is None


# ---- totals -------------------------------------------------------------------------------------------------------
def row(label, value, y):
    return [(label, 40, y, 300, y + 30), (value, 600, y, 700, y + 30)]


def test_tax_total_line_is_not_the_invoice_total():
    cells = row("TOTAL", "28.90", 100) + row("TAX TOTAL:", "1.64", 400)
    assert extract_invoice(doc_from(cells)).value("total_amount") == 28.90


def test_gst_included_in_total_and_gst_payable_are_tax_not_total():
    cells = row("Total Incl. GST@6%", "RM 50.80", 100) + row("GST @6% included in total", "RM 2.88", 160) \
        + row("GST payable(6%):", "0.26", 220)
    assert extract_invoice(doc_from(cells)).value("total_amount") == 50.80


def test_total_printed_below_rounding_is_final_and_not_rounded_twice():
    cells = row("Total Sales(Inclusive of GST):", "100.90", 300) + row("Rounding", "0.02", 240)
    assert extract_invoice(doc_from(cells)).value("total_amount") == 100.90


def test_pre_rounding_total_is_adjusted():
    cells = row("TOTAL AMT.", "60.31", 100) + row("ROUNDING ADJ.", "-0.01", 160)
    inv = extract_invoice(doc_from(cells))
    assert inv.value("grand_total") == 60.31 and inv.value("total_amount") == 60.30


def test_a_stray_cell_between_label_and_amount_is_skipped():
    cells = [("TOTAL", 76, 1710, 259, 1759), ("AIN", 492, 1703, 818, 1941), ("55.10", 756, 1713, 892, 1768)]
    assert extract_invoice(doc_from(cells, w=2481, h=3508)).value("total_amount") == 55.10


def test_ocr_misreads_of_total_and_currency_prefix():
    assert extract_invoice(doc_from(stack("Grand Tota1 RM51.30"))).value("total_amount") == 51.30


def test_total_amount_on_the_row_below_its_label():
    cells = [("Total", 19, 1209, 209, 1252), ("RM1.00", 507, 1252, 689, 1295)]
    assert extract_invoice(doc_from(cells)).value("total_amount") == 1.00


def test_nonsense_rounding_value_is_ignored():
    cells = row("Total Sales (Inclusive GST)", "22.91", 100) + row("Rounding", "22.90", 160)
    assert extract_invoice(doc_from(cells)).value("total_amount") == 22.91


# ---- other fixes ----------------------------------------------------------------------------------------------------
def test_customer_service_hotline_is_not_a_customer():
    assert extract_invoice(doc_from(stack("Customer Service Hotline : 03-2726-5600"))).value("customer_name") is None


def test_table_header_words_are_not_supplier_names():
    cells = [("Qty.U.Price", 40, 60, 300, 120), ("Customer Copy", 40, 150, 300, 190), ("Real Shop Traders", 40, 240, 400, 290)]
    assert extract_invoice(doc_from(cells)).value("supplier_name") == "Real Shop Traders"


def test_amount_helpers():
    assert parse_amount("66 15") == 66.15 and has_dropped_decimal("66 15") and not has_dropped_decimal("66.15")
    assert parse_amount("5.40 SR", tax_code=True) == 5.40 and parse_amount("5.40 SR") is None


def test_description_continuation_under_an_item_without_description_does_not_crash():
    cells = [("Qty", 40, 100, 120, 130), ("Item", 160, 100, 300, 130), ("Total", 600, 100, 700, 130),
             ("2", 40, 160, 60, 190), ("", 160, 160, 300, 190), ("12.00", 600, 160, 700, 190),
             ("wrapped text", 160, 195, 400, 225)]
    extract_invoice(doc_from(cells))          # used to raise TypeError


# ---- preprocessing --------------------------------------------------------------------------------------------------
def test_preprocessing_does_not_denoise_by_default():
    """Denoising erased decimal points on thermal receipts ('66.15' -> '66 15')."""
    img = np.full((1600, 800, 3), 255, np.uint8)
    _, steps = imgp.preprocess(img)
    assert not any(s in ("denoise", "clahe") for s in steps)
    _, steps = imgp.preprocess(img, denoise=True, enhance_contrast=True)
    assert "denoise" in steps and "clahe" in steps
