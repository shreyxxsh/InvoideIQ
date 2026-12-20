"""Score the extractor against hand-checked values (tests/fixtures/receipts/expected.json).

    python tools/evaluate_receipts.py OCR_JSON_DIR          # saved OCR .json files named <id>.json
    python tools/evaluate_receipts.py IMAGE_DIR --ocr rapidocr   # run OCR on <id>.jpg first

Prints, per receipt, which of supplier / date / invoice no / total / line items were right.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.data_extractor import extract_invoice, load_document_result  # noqa: E402

EXPECTED = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "receipts" / "expected.json"
norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())                    # noqa: E731


def score(inv, exp) -> dict[str, bool]:
    v = inv.value
    got = [(norm(i.description), i.quantity, i.total) for i in inv.items]
    want = [(norm(d), q, t) for d, q, t in exp["items"]]
    close = lambda a, b: (a is None and b is None) or (a is not None and b is not None and abs(a - b) < 0.006)   # noqa: E731
    item_ok = len(got) == len(want) and all(
        w[0] in g[0] and close(g[1], w[1]) and close(g[2], w[2]) for g, w in zip(got, want, strict=True))
    return {
        "supplier": norm(v("supplier_name")) == norm(exp["supplier"]),
        "date": v("invoice_date") == exp["date"],
        "invoice_no": v("invoice_number") == exp["invoice"],
        "total": close(v("total_amount"), exp["total"]),
        "items": item_ok,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--ocr", choices=["rapidocr", "paddleocr"], help="run OCR on <id>.jpg files instead of loading <id>.json")
    args = ap.parse_args()
    expected = json.loads(EXPECTED.read_text())
    totals = {k: 0 for k in ("supplier", "date", "invoice_no", "total", "items")}
    n = 0
    for rid, exp in expected.items():
        if args.ocr:
            from app.services.invoice_pipeline import process_document
            from app.services.ocr_engine import get_engine
            img = next(iter(Path(args.folder).glob(f"{rid}.*")), None)
            if img is None:
                continue
            doc = process_document(img, lambda: get_engine(args.ocr))
        else:
            f = Path(args.folder) / f"{rid}.json"
            if not f.exists():
                continue
            doc = load_document_result(f)
        res = score(extract_invoice(doc), exp)
        n += 1
        for k, ok in res.items():
            totals[k] += ok
        print(f"{rid}  " + "  ".join(f"{k}={'OK ' if ok else 'XX '}" for k, ok in res.items()))
    if n:
        print(f"\n{n} receipts: " + ", ".join(f"{k} {v}/{n}" for k, v in totals.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
