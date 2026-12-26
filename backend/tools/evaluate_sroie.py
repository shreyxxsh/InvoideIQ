"""Score supplier / date / total extraction on the public SROIE receipt dataset.

    python tools/evaluate_sroie.py --img data/img --key data/key --cache ocr_cache --engine paddleocr
Ground truth (company/date/total) comes from <id>.json or <id>.txt in --key (the original SROIE
download calls this folder "entities"; the files hold the same small JSON object). OCR results are cached in --cache,
so repeated runs only re-run the (fast) extraction. Use --start/--count to process a slice.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.data_extractor import extract_invoice, load_document_result  # noqa: E402
from app.services.text_utils import parse_date  # noqa: E402

norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())                              # noqa: E731


def gt_total(t: str):
    m = re.search(r"\d[\d,]*\.?\d*", (t or "").replace(" ", ""))
    return float(m.group(0).replace(",", "")) if m else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--img", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--engine", default="rapidocr", choices=["rapidocr", "paddleocr"])
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--count", type=int, default=10_000)
    ap.add_argument("--show-fails", action="store_true")
    ap.add_argument("--time-limit", type=float, default=1e9, help="stop OCR-ing new images after N seconds")
    args = ap.parse_args()

    cache = Path(args.cache)
    cache.mkdir(parents=True, exist_ok=True)
    imgs = sorted(Path(args.img).glob("*.jpg"))[args.start:args.start + args.count]
    t0, engine = time.time(), None
    n = 0
    hits = {"supplier": 0, "supplier_close": 0, "date": 0, "total": 0}
    fails = []
    for img in imgs:
        key = next((k for k in (Path(args.key) / f"{img.stem}.json", Path(args.key) / f"{img.stem}.txt") if k.exists()), None)
        if key is None:
            continue
        cf = cache / f"{img.stem}.json"
        if not cf.exists():
            if time.time() - t0 > args.time_limit:
                continue
            from app.services.invoice_pipeline import process_document
            from app.services.ocr_engine import get_engine
            engine = engine or get_engine(args.engine)
            doc = process_document(img, lambda e=engine: e)
            d = doc.to_dict()
            for p in d["pages"]:
                for l in p["lines"]:
                    l.pop("polygon", None)
            cf.write_text(json.dumps(d))
        gt = json.loads(key.read_text(encoding="utf-8", errors="ignore"))
        inv = extract_invoice(load_document_result(cf))
        n += 1
        sup, dt, tot = inv.value("supplier_name"), inv.value("invoice_date"), inv.value("total_amount")
        ok_sup = norm(sup) == norm(gt["company"])
        close = difflib.SequenceMatcher(None, norm(sup), norm(gt["company"])).ratio() >= 0.85
        gd = parse_date(gt["date"])[0]
        ok_date = gd is not None and dt == gd.isoformat()
        gtt = gt_total(gt["total"])
        ok_tot = tot is not None and gtt is not None and abs(tot - gtt) < 0.006
        hits["supplier"] += ok_sup
        hits["supplier_close"] += ok_sup or close
        hits["date"] += ok_date
        hits["total"] += ok_tot
        if not (ok_sup or close) or not ok_date or not ok_tot:
            fails.append((img.stem, [] + ([] if ok_sup or close else [("supplier", sup, gt["company"])])
                          + ([] if ok_date else [("date", dt, gt["date"])]) + ([] if ok_tot else [("total", tot, gt["total"])])))
    if n:
        print(f"{n} receipts | supplier exact {hits['supplier']}/{n} ({hits['supplier']/n:.0%}), close(>=0.85) {hits['supplier_close']}/{n} "
              f"({hits['supplier_close']/n:.0%}) | date {hits['date']}/{n} ({hits['date']/n:.0%}) | total {hits['total']}/{n} ({hits['total']/n:.0%})")
    if args.show_fails:
        for rid, f in fails:
            print(rid, "; ".join(f"{k}: got {g!r} want {w!r}" for k, g, w in f))
    return 0


if __name__ == "__main__":
    sys.exit(main())
