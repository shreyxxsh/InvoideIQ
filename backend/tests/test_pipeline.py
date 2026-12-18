import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import make_sample_invoices as gen
from app.services import image_processor as imgp
from app.services.invoice_pipeline import process_document
from app.services.layout import lines_to_text
from app.services.ocr_engine import OCREngine
from app.services.ocr_types import InvoiceProcessingError, TextLine


class FakeEngine(OCREngine):
    name = "fake"

    def __init__(self):
        self.calls = 0

    def recognize(self, image):
        self.calls += 1
        h, w = image.shape[:2]
        return [TextLine("Invoice No: INV-001", [10, 10, 200, 30], 0.95),
                TextLine("Total  1180.00", [10, 50, 200, 70], 0.60)]


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    d = tmp_path_factory.mktemp("samples")
    import pymupdf
    digital = d / "digital.pdf"
    gen.make_digital_pdf(digital)
    doc = pymupdf.open(str(digital))
    pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    img = gen.degrade(np.ascontiguousarray(rgb[:, :, ::-1]))
    jpg = d / "scan.jpg"
    jpg.write_bytes(cv2.imencode(".jpg", img)[1].tobytes())
    scanned_pdf = d / "scan.pdf"
    out = pymupdf.open()
    out.new_page(width=595, height=842).insert_image(out[0].rect, stream=jpg.read_bytes())
    out.save(str(scanned_pdf))
    return digital, jpg, scanned_pdf


def test_digital_pdf_skips_ocr(samples):
    eng = FakeEngine()
    res = process_document(samples[0], lambda: eng)
    assert res.pages[0].method == "digital_text"
    assert eng.calls == 0 and res.ocr_engine is None
    assert "INV-2026-001" in res.full_text and "3540.00" in res.full_text


def test_scanned_pdf_uses_ocr(samples):
    eng = FakeEngine()
    res = process_document(samples[2], lambda: eng)
    assert res.pages[0].method == "ocr" and eng.calls == 1
    assert res.pages[0].preprocessing  # steps recorded
    assert any("low average" in w for w in res.warnings)  # avg conf 0.775


def test_image_uses_ocr(samples):
    res = process_document(samples[1], lambda: FakeEngine())
    assert res.file_type == "image" and res.pages[0].method == "ocr"


def test_force_ocr_on_digital(samples):
    eng = FakeEngine()
    res = process_document(samples[0], lambda: eng, force_ocr=True)
    assert res.pages[0].method == "ocr" and eng.calls == 1


def test_scanned_without_engine_errors(samples):
    with pytest.raises(InvoiceProcessingError):
        process_document(samples[2])


def test_bad_inputs(tmp_path):
    with pytest.raises(InvoiceProcessingError):
        process_document(tmp_path / "missing.pdf")
    bad = tmp_path / "x.docx"; bad.write_text("hi")
    with pytest.raises(InvoiceProcessingError):
        process_document(bad)
    corrupt = tmp_path / "c.pdf"; corrupt.write_bytes(b"not a pdf")
    with pytest.raises(InvoiceProcessingError):
        process_document(corrupt)


def test_deskew_recovers_angle(samples):
    import pymupdf
    doc = pymupdf.open(str(samples[0]))
    pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
    rgb = np.ascontiguousarray(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)[:, :, ::-1])
    tilted = imgp.rotate_image(rgb, 3.0)
    assert abs(imgp.estimate_skew_angle(tilted) - (-3.0)) <= 0.75
    assert abs(imgp.estimate_skew_angle(rgb)) <= 0.75


def test_row_grouping():
    lines = [TextLine("B", [100, 10, 120, 30], 1), TextLine("A", [10, 12, 30, 32], 1),
             TextLine("C", [10, 60, 30, 80], 1)]
    assert lines_to_text(lines) == "A  B\nC"
