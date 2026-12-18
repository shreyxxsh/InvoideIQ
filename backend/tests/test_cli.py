import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import invoice_cli  # noqa: E402
import ocr_cli  # noqa: E402
from app.services.ocr_engine import get_engine  # noqa: E402
from app.services.ocr_types import InvoiceProcessingError  # noqa: E402

PDF = ROOT.parent / "sample_invoices" / "digital_invoice.pdf"


def test_invoice_cli_end_to_end_on_a_digital_pdf(tmp_path, capsys):
    assert invoice_cli.main([str(PDF), "-o", str(tmp_path)]) == 0
    for name in ("digital_invoice.json", "digital_invoice.txt", "digital_invoice.extracted.json", "invoices.xlsx"):
        assert (tmp_path / name).exists(), name
    assert "INV-2026-001" in capsys.readouterr().out
    assert "Invoices" in load_workbook(tmp_path / "invoices.xlsx").sheetnames


def test_invoice_cli_reextracts_from_saved_ocr_json_in_a_folder(tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    assert invoice_cli.main([str(PDF), "-o", str(first)]) == 0
    # folder now holds digital_invoice.json AND digital_invoice.extracted.json: only the OCR json is an input
    assert invoice_cli.main([str(first), "-o", str(second), "--no-excel"]) == 0
    assert (second / "digital_invoice.extracted.json").exists()


def test_ocr_cli_still_works(tmp_path):
    assert ocr_cli.main([str(PDF), "-o", str(tmp_path), "--quiet"]) == 0
    assert "INV-2026-001" in (tmp_path / "digital_invoice.txt").read_text()


def test_clis_report_bad_input_with_nonzero_exit(tmp_path):
    bad = tmp_path / "notes.txt"
    bad.write_text("hi")
    assert invoice_cli.main([str(bad), "-o", str(tmp_path / "o")]) == 1
    assert ocr_cli.main([str(bad), "-o", str(tmp_path / "o2")]) == 1


def test_engine_registry_knows_both_engines():
    assert get_engine("paddleocr").name == "paddleocr"
    assert get_engine("rapidocr").name == "rapidocr"
    with pytest.raises(InvoiceProcessingError):
        get_engine("nope")
