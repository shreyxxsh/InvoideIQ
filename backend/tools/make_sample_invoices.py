"""Generate synthetic test invoices: a digital PDF, a scanned-style PDF and a
JPG photo-style image. Run from backend/:  python tools/make_sample_invoices.py
(needs `pip install reportlab`; all data is fictional)."""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ITEMS = [("Product A", "8471", 10, 100.00), ("Product B", "8473", 5, 200.00),
         ("Product C", "8517", 20, 50.00)]


def make_digital_pdf(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    w, h = A4
    c.setFont("Helvetica-Bold", 18); c.drawString(50, h - 60, "TAX INVOICE")
    c.setFont("Helvetica", 10)
    rows = ["Supplier: ABC Distributors", "GSTIN: 27ABCDE1234F1Z5",
            "Invoice No: INV-2026-001", "Invoice Date: 15/12/2026",
            "Bill To: XYZ Enterprises, Pune"]
    for i, r in enumerate(rows):
        c.drawString(50, h - 90 - i * 16, r)
    y = h - 200
    heads = [("Item", 50), ("HSN", 220), ("Qty", 290), ("Rate", 350), ("Amount", 440)]
    c.setFont("Helvetica-Bold", 10)
    for t, x in heads: c.drawString(x, y, t)
    c.line(50, y - 4, 520, y - 4)
    c.setFont("Helvetica", 10)
    sub = 0.0
    for name, hsn, qty, rate in ITEMS:
        y -= 18; amt = qty * rate; sub += amt
        for t, x in zip([name, hsn, str(qty), f"{rate:.2f}", f"{amt:.2f}"], [50, 220, 290, 350, 440], strict=True):
            c.drawString(x, y, t)
    y -= 40
    for label, val in [("Subtotal", sub), ("CGST 9%", sub * .09), ("SGST 9%", sub * .09), ("Total (Rs.)", sub * 1.18)]:
        c.drawString(350, y, label); c.drawString(440, y, f"{val:.2f}"); y -= 16
    c.showPage(); c.save()


def degrade(img: np.ndarray, angle: float = 2.0) -> np.ndarray:
    """Make a clean render look like a slightly skewed, noisy scan."""
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    img = cv2.warpAffine(img, m, (w, h), borderValue=(235, 235, 235))
    img = cv2.GaussianBlur(img, (3, 3), 0)
    rng = np.random.default_rng(0)
    noise = rng.normal(0, 8, img.shape)
    return np.clip(img.astype(float) + noise, 0, 255).astype(np.uint8)


def main() -> None:
    out = Path(__file__).resolve().parents[2] / "sample_invoices"
    out.mkdir(exist_ok=True)
    digital = out / "digital_invoice.pdf"
    make_digital_pdf(digital)

    doc = pymupdf.open(str(digital))
    pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(150 / 72, 150 / 72), alpha=False)
    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    scan = degrade(np.ascontiguousarray(rgb[:, :, ::-1]))
    ok, buf = cv2.imencode(".jpg", scan, [cv2.IMWRITE_JPEG_QUALITY, 70])
    (out / "scanned_invoice.jpg").write_bytes(buf.tobytes())

    # Image-only PDF (no text layer) to exercise the scanned-PDF route
    img_pdf = pymupdf.open()
    page = img_pdf.new_page(width=A4[0], height=A4[1])
    page.insert_image(page.rect, stream=buf.tobytes())
    img_pdf.save(str(out / "scanned_invoice.pdf"))
    print("Wrote:", *sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    sys.exit(main())
