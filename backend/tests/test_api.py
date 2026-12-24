import io
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.api import invoice_routes
from app.main import app
from app.services import invoice_service, processing_service
from app.services.ocr_engine import OCREngine
from app.services.ocr_types import TextLine

SAMPLES = ROOT.parent / "sample_invoices"
FIX = Path(__file__).parent / "fixtures"


class FixtureEngine(OCREngine):
    """Returns the saved GreenMart OCR lines, so the scanned-PDF path runs without a real OCR engine."""
    name = "rapidocr"          # replays RapidOCR output, so it must be treated like RapidOCR

    def recognize(self, image):
        d = json.loads((FIX / "greenmart_rapidocr.json").read_text())
        return [TextLine(**l) for l in d["pages"][0]["lines"]]


@pytest.fixture(scope="module")
def client():
    processing_service.set_engine_factory(FixtureEngine)
    with TestClient(app) as c:
        yield c
    processing_service.set_engine_factory(None)


def upload(client, name, data, ctype="application/pdf"):
    r = client.post("/api/invoices/upload", files=[("files", (name, data, ctype))])
    return r, r.json()


@pytest.fixture(scope="module")
def greenmart(client):
    r, body = upload(client, "greenmart.pdf", (SAMPLES / "greenmart_digital_invoice.pdf").read_bytes())
    assert r.status_code == 202 and body[0]["status"] == "processing"
    return body[0]["id"]


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_upload_runs_ocr_and_stores_everything(client, greenmart):
    inv = client.get(f"/api/invoices/{greenmart}").json()
    assert inv["processing_status"] == "needs_review"            # dummy GSTIN checksum warnings
    assert inv["invoice_number"] == "GM-2026-204" and inv["total_amount"] == 1267.0
    assert inv["source_file"] == "greenmart.pdf" and inv["file_type"] == "pdf"
    assert [i["description"] for i in inv["items"]][0] == "Toor Dal 1kg" and len(inv["items"]) == 4
    assert inv["items"][0]["hsn_code"] == "0713"
    assert inv["field_meta"]["total_amount"]["confidence"] > 0.9


def test_exact_duplicate_file_is_not_reprocessed(client, greenmart):
    r, body = upload(client, "again.pdf", (SAMPLES / "greenmart_digital_invoice.pdf").read_bytes())
    assert body[0]["status"] == "duplicate_file" and body[0]["id"] == greenmart


def test_bad_uploads_rejected(client):
    r, body = upload(client, "notes.txt", b"hello", "text/plain")
    assert r.status_code == 422 and body[0]["status"] == "rejected"
    r, body = upload(client, "empty.pdf", b"")
    assert body[0]["status"] == "rejected"


def test_corrupt_pdf_ends_up_failed_with_message(client):
    r, body = upload(client, "broken.pdf", b"%PDF-1.4 not really")
    inv = client.get(f"/api/invoices/{body[0]['id']}").json()
    assert inv["processing_status"] == "failed" and inv["error_message"]
    assert client.patch(f"/api/invoices/{inv['id']}", json={"supplier_name": "x"}).status_code == 409


def test_logical_duplicate_different_file_same_invoice(client):
    pdf = (SAMPLES / "digital_invoice.pdf").read_bytes()
    _, a = upload(client, "abc1.pdf", pdf)
    _, b = upload(client, "abc2.pdf", pdf + b"\n% re-scanned copy\n")          # different bytes, same invoice
    assert b[0]["status"] == "processing"
    first = client.get(f"/api/invoices/{a[0]['id']}").json()
    second = client.get(f"/api/invoices/{b[0]['id']}").json()
    assert first["duplicate_of_id"] is None and second["duplicate_of_id"] == a[0]["id"]
    assert any(i["field"] == "duplicate" for i in second["issues"])


def test_list_search_and_filters(client, greenmart):
    assert client.get("/api/invoices?q=GM-2026").json()["total"] == 1
    assert client.get("/api/invoices?supplier=green").json()["total"] == 1
    assert client.get("/api/invoices?status=failed").json()["total"] >= 1
    assert client.get("/api/invoices?limit=1").json()["items"].__len__() == 1


def test_correction_flow_verify_reports_and_export(client, greenmart):
    # a wrong total is detected, corrected, logged, and re-validated
    r = client.patch(f"/api/invoices/{greenmart}", json={"total_amount": 9999, "customer_name": "Sunrise Grocery Pvt"})
    assert r.status_code == 200 and r.json()["total_amount"] == 9999
    assert any("round-off" in i["message"] for i in r.json()["issues"])
    assert r.json()["field_meta"]["total_amount"]["method"] == "user"
    inv = client.patch(f"/api/invoices/{greenmart}", json={
        "total_amount": 1267.0, "items": [{**{k: v for k, v in it.items() if k in (
            "description", "hsn_code", "quantity", "uom", "mrp", "unit_price", "discount", "taxable_value",
            "tax_rate", "cgst", "sgst", "igst", "total")}, **({"quantity": 2} if n == 0 else {})}
            for n, it in enumerate(client.get(f"/api/invoices/{greenmart}").json()["items"])]}).json()
    assert inv["total_amount"] == 1267.0 and inv["items"][0]["quantity"] == 2
    assert not any("round-off" in i["message"] for i in inv["issues"])

    # unknown fields are rejected, verified invoices can't be silently reprocessed
    assert client.patch(f"/api/invoices/{greenmart}", json={"nonsense": 1}).status_code == 422
    v = client.post(f"/api/invoices/{greenmart}/verify")
    assert v.status_code == 200 and v.json()["processing_status"] == "verified" and v.json()["verified_at"]
    assert client.post(f"/api/invoices/{greenmart}/reprocess").status_code == 409

    # reports count only verified invoices by default
    s = client.get("/api/reports/summary").json()
    assert s["totals"]["invoices"] == 1 and s["totals"]["total"] == 1267.0
    assert s["by_supplier"][0]["supplier"] == "Green Mart Traders"
    assert s["by_month"][0]["month"] == "2026-02"
    assert [(r["rate"], r["taxable"]) for r in s["gst_by_rate"]] == [(5.0, 560.0), (18.0, 575.0)]
    assert client.get("/api/reports/summary?include_unverified=true").json()["totals"]["invoices"] >= 2

    # Excel export: 6 sheets, summary sheets are live formulas
    x = client.get("/api/export/excel")
    assert x.status_code == 200 and "spreadsheetml" in x.headers["content-type"]
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames[:3] == ["Invoices", "Line Items", "Review Flags"] and len(wb.sheetnames) == 6
    assert wb["Supplier Summary"]["E2"].value.startswith("=SUMIFS")
    assert wb["Line Items"].max_row == 5

    # an edit after verification drops it back to review
    again = client.patch(f"/api/invoices/{greenmart}", json={"supplier_name": "GreenMart Traders"}).json()
    assert again["processing_status"] != "verified" and again["verified_at"] is None


def test_page_image_and_original_file(client, greenmart):
    img = client.get(f"/api/invoices/{greenmart}/pages/1/image")
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"
    assert client.get(f"/api/invoices/{greenmart}/pages/9/image").status_code == 404
    assert client.get(f"/api/invoices/{greenmart}/file").content[:4] == b"%PDF"


def test_delete_removes_everything(client):
    _, b = upload(client, "del.pdf", (SAMPLES / "digital_invoice.pdf").read_bytes() + b"\n% another\n")
    iid = b[0]["id"]
    assert client.delete(f"/api/invoices/{iid}").status_code == 204
    assert client.get(f"/api/invoices/{iid}").status_code == 404


# ---- regression tests for bugs found in the code review ---------------------------------------
ABC = (SAMPLES / "digital_invoice.pdf").read_bytes()
GM = (SAMPLES / "greenmart_digital_invoice.pdf").read_bytes()


def test_processing_failure_never_leaves_invoice_stuck(client, monkeypatch):
    """An error raised at commit time used to leave the invoice in 'processing' forever."""
    orig = invoice_service.apply_extraction

    def bad(db, inv, doc, ext):
        orig(db, inv, doc, ext)
        inv.source_file = None                      # NOT NULL violation, surfaces at commit()
    monkeypatch.setattr(processing_service, "apply_extraction", bad)
    _, body = upload(client, "boom.pdf", GM + b"\n% boom\n")
    inv = client.get(f"/api/invoices/{body[0]['id']}").json()
    assert inv["processing_status"] == "failed" and "Unexpected error" in inv["error_message"]


def test_timestamps_are_timezone_aware(client, greenmart):
    inv = client.get(f"/api/invoices/{greenmart}").json()
    assert inv["created_at"].endswith(("Z", "+00:00")) and inv["updated_at"].endswith(("Z", "+00:00"))


def test_same_filename_different_invoices_get_unique_excel_keys(client):
    ids = []
    for data in (ABC + b"\n% k1\n", GM + b"\n% k2\n"):
        _, body = upload(client, "invoice.pdf", data)            # same filename, different invoices
        ids.append(body[0]["id"])
        client.post(f"/api/invoices/{body[0]['id']}/verify?force=true")
    wb = load_workbook(io.BytesIO(client.get("/api/export/excel", params={"ids": ids}).content))
    inv_ws, item_ws = wb["Invoices"], wb["Line Items"]
    col = lambda ws, h: [c.value for c in ws[1]].index(h) + 1       # noqa: E731
    refs = [inv_ws.cell(row=r, column=col(inv_ws, "Ref")).value for r in (2, 3)]
    assert len(set(refs)) == 2
    per_ref = [item_ws.cell(row=r, column=col(item_ws, "Ref")).value for r in range(2, item_ws.max_row + 1)]
    assert sorted(per_ref.count(r) for r in refs) == [3, 4]          # each invoice owns its own lines
    ref_letter = inv_ws.cell(row=1, column=col(inv_ws, "Ref")).column_letter
    assert f"${ref_letter}2" in inv_ws.cell(row=2, column=col(inv_ws, "Items Total (calc)")).value


def test_flagged_duplicate_cannot_be_verified_without_force(client):
    _, a = upload(client, "d1.pdf", ABC + b"\n% x1\n")
    _, b = upload(client, "d2.pdf", ABC + b"\n% x2\n")
    url = f"/api/invoices/{b[0]['id']}/verify"
    r = client.post(url)
    assert r.status_code == 409 and "duplicate" in r.json()["detail"].lower()
    assert client.post(url + "?force=true").status_code == 200


def test_bad_numbers_and_oversized_text_are_rejected(client, greenmart):
    url, h = f"/api/invoices/{greenmart}", {"content-type": "application/json"}
    before = client.get(url).json()["total_amount"]
    assert client.patch(url, content='{"total_amount": NaN}', headers=h).status_code == 422
    assert client.patch(url, json={"total_amount": 1e15}).status_code == 422
    assert client.patch(url, json={"invoice_number": "X" * 500}).status_code == 422
    assert client.patch(url, json={"items": [{"tax_rate": 500}]}).status_code == 422
    assert client.get(url).json()["total_amount"] == before          # nothing was wiped


def test_search_wildcards_are_literal(client, greenmart):
    assert client.get("/api/invoices", params={"q": "%"}).json()["total"] == 0
    assert client.get("/api/invoices", params={"q": "_"}).json()["total"] == 0
    assert client.get("/api/invoices", params={"q": "GM-2026"}).json()["total"] >= 1


def test_oversized_upload_rejected_before_reading(client, monkeypatch):
    from dataclasses import replace
    monkeypatch.setattr(invoice_routes, "settings", replace(invoice_routes.settings, max_upload_mb=0))
    r, body = upload(client, "big.pdf", b"%PDF-1.4 x")
    assert r.status_code == 422 and "exceeds" in body[0]["message"]


def test_text_starting_with_equals_is_never_a_formula(client, greenmart):
    client.patch(f"/api/invoices/{greenmart}", json={"customer_name": '=HYPERLINK("http://evil")'})
    wb = load_workbook(io.BytesIO(client.get("/api/export/excel", params={"ids": [greenmart]}).content))
    cells = [c for row in wb["Invoices"].iter_rows() for c in row if c.value == '=HYPERLINK("http://evil")']
    assert cells and all(c.data_type == "s" for c in cells)


def test_detail_exposes_page_size_so_boxes_can_be_drawn(client, greenmart):
    inv = client.get(f"/api/invoices/{greenmart}").json()
    pg = inv["pages"][0]
    assert pg["page"] == 1 and pg["method"] == "ocr" and pg["dpi"] == 200 and pg["width"] > 1000 and pg["height"] > 1000
    boxes = [m["bbox"] for m in inv["field_meta"].values() if m["bbox"]]
    assert boxes and all(0 <= b[0] < b[2] <= pg["width"] and 0 <= b[1] < b[3] <= pg["height"] for b in boxes)


def test_digital_pdf_pages_use_the_same_pixel_space(client):
    _, body = upload(client, "digital.pdf", ABC + b"\n% pages\n")
    inv = client.get(f"/api/invoices/{body[0]['id']}").json()
    pg = inv["pages"][0]
    assert pg["method"] == "digital_text" and pg["width"] == round(595.276 * 200 / 72) or pg["width"] > 1000
    assert all(0 <= m["bbox"][2] <= pg["width"] and m["bbox"][3] <= pg["height"] for m in inv["field_meta"].values() if m["bbox"])


def test_accuracy_report_measures_what_humans_corrected(client):
    import uuid
    from app.database import connection
    from app.models import Invoice
    from app.services.accuracy_service import compute

    _, body = upload(client, "acc.pdf", GM + b"\n% accuracy\n")
    iid = body[0]["id"]
    keys = ("description", "hsn_code", "quantity", "uom", "mrp", "unit_price", "discount", "taxable_value",
            "tax_rate", "cgst", "sgst", "igst", "total")
    items = [{k: it[k] for k in keys} for it in client.get(f"/api/invoices/{iid}").json()["items"]]
    items[0]["total"] = 111.0                                   # one wrong line item...
    client.patch(f"/api/invoices/{iid}", json={"customer_name": "Someone Else", "items": items})   # ...and a wrong name
    assert client.post(f"/api/invoices/{iid}/verify?force=true").status_code == 200

    with connection.SessionLocal() as db:
        rep = compute([db.get(Invoice, uuid.UUID(iid))])
    f = rep["fields"]
    assert rep["invoices"] == 1 and rep["fully_correct_invoices"] == 0
    assert (f["customer_name"]["extracted"], f["customer_name"]["correct"]) == (1, 0)
    assert f["invoice_number"]["precision"] == 1.0 and f["total_amount"]["recall"] == 1.0
    assert (rep["line_items"]["extracted"], rep["line_items"]["correct"]) == (4, 3)
    assert 0 < rep["overall"]["precision"] < 1
    api = client.get("/api/reports/accuracy").json()
    assert api["invoices"] >= 1 and "avg_processing_s" in api


def test_oversized_extracted_values_do_not_break_storage(client):
    """PostgreSQL rejects text longer than the column; SQLite silently accepts it. Long item codes, runaway OCR
    tokens and very long filenames must be clipped, not crash processing."""
    from app.database import connection
    from app.models import Invoice
    from app.services.invoice_types import FIELD_NAMES, ExtractedInvoice, Field, LineItem

    name = "x" * 400 + ".pdf"                                       # 404-char filename
    _, body = upload(client, name, ABC + b"\n% long name\n")
    iid = body[0]["id"]
    assert client.get(f"/api/invoices/{iid}").json()["processing_status"] != "failed"
    assert len(client.get(f"/api/invoices/{iid}").json()["source_file"]) <= 255

    fields = {n: Field() for n in FIELD_NAMES}
    fields["invoice_number"] = Field(value="9" * 150, confidence=0.9)
    fields["supplier_name"] = Field(value="S" * 400, confidence=0.9)
    fields["supplier_gstin"] = Field(value="G" * 40, confidence=0.9)
    item = LineItem(row=1, description="d" * 3000, hsn_code="200033100148002149", uom="PIECES-OF-SOMETHING-LONG", total=5.0)
    ext = ExtractedInvoice(source_file="a.pdf", sha256="s", extractor_version="t", fields=fields, items=[item])
    with connection.SessionLocal() as db:
        inv = db.get(Invoice, __import__("uuid").UUID(iid))
        from app.services.invoice_service import apply_extraction
        from app.services.ocr_types import DocumentResult
        doc = DocumentResult(source_file="a.pdf", file_type="pdf", sha256="s", num_pages=1, pages=[], full_text="",
                             processing_time_s=0, created_at="")
        apply_extraction(db, inv, doc, ext)
        db.commit()                                                 # raises on PostgreSQL before the fix
        db.refresh(inv)
        assert len(inv.invoice_number) <= 100 and len(inv.supplier_name) <= 255 and len(inv.supplier_gstin) <= 20
        assert inv.items[0].hsn_code is None or len(inv.items[0].hsn_code) <= 12
        assert len(inv.items[0].uom) <= 20
