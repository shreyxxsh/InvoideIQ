"""InvoiceIQ - OCR + extraction + validation + Excel, end to end.

Usage:
    python invoice_cli.py invoice.pdf
    python invoice_cli.py ..\\real_invoices -o output_real --engine rapidocr
    python invoice_cli.py output\\scan.json          # re-extract from saved OCR (no OCR re-run)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from app.services.cli_utils import collect_files, save_ocr_outputs
from app.services.data_extractor import extract_invoice, load_document_result
from app.services.excel_generator import write_workbook
from app.services.invoice_pipeline import SUPPORTED_EXTENSIONS, process_document
from app.services.ocr_engine import get_engine
from app.services.ocr_types import InvoiceProcessingError


def summary(inv) -> str:
    money = lambda n: "-" if inv.value(n) is None else f"{inv.value(n):,.2f}"
    lines = [
        f"  Invoice No : {inv.value('invoice_number')}    Date: {inv.value('invoice_date')}",
        f"  Supplier   : {inv.value('supplier_name')}  (GSTIN {inv.value('supplier_gstin')})",
        f"  Customer   : {inv.value('customer_name')}  (GSTIN {inv.value('customer_gstin')})",
        f"  Subtotal {money('subtotal')} | CGST {money('cgst')} | SGST {money('sgst')} | IGST {money('igst')} "
        f"| Grand {money('grand_total')} | Round-off {money('round_off')} | TOTAL {money('total_amount')}",
        f"  Line items : {len(inv.items)}"]
    for it in inv.items:
        lines.append(f"    {it.row}. {it.description} | HSN {it.hsn_code} | qty {it.quantity} | "
                     f"rate {it.unit_price} | taxable {it.taxable_value} | tax% {it.tax_rate} | total {it.total}")
    lines.append(f"  Status     : {'NEEDS REVIEW' if inv.needs_review else 'OK'}")
    for i in inv.issues:
        lines.append(f"    [{i.severity.upper()}] {i.field}: {i.message}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Extract invoice data to JSON and Excel.")
    ap.add_argument("inputs", nargs="+", help="invoice files/folders, or saved OCR .json files")
    ap.add_argument("-o", "--output-dir", default="output")
    ap.add_argument("--engine", default="paddleocr", choices=["paddleocr", "rapidocr"])
    ap.add_argument("--excel", default="invoices.xlsx", help="workbook name inside output dir")
    ap.add_argument("--no-excel", action="store_true")
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--no-preprocess", action="store_true")
    ap.add_argument("--enhance", action="store_true", help="also denoise + boost contrast (faded scans only; can erase decimal points)")
    ap.add_argument("--force-ocr", action="store_true")
    ap.add_argument("--debug", action="store_true", help="save OCR box images")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    files = collect_files(args.inputs, SUPPORTED_EXTENSIONS | {".json"}, skip_suffix=".extracted.json")
    if not files:
        print("No supported files found.", file=sys.stderr)
        return 2
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    engine = None

    def engine_factory():
        nonlocal engine
        if engine is None:
            logging.info("Loading OCR engine '%s'...", args.engine)
            engine = get_engine(args.engine)
        return engine

    results, failures = [], 0
    for f in files:
        try:
            if f.suffix.lower() == ".json":
                doc = load_document_result(f)
            else:
                doc = process_document(f, engine_factory, dpi=args.dpi, preprocess=not args.no_preprocess, enhance=args.enhance,
                                       force_ocr=args.force_ocr, debug_dir=(out / "debug") if args.debug else None)
                save_ocr_outputs(doc, f.stem, out)
            inv = extract_invoice(doc)
        except InvoiceProcessingError as exc:
            failures += 1
            print(f"[FAILED] {f.name}: {exc}", file=sys.stderr)
            continue
        except Exception:
            failures += 1
            logging.exception("Unexpected error processing %s", f.name)
            continue
        (out / f"{doc.source_file.rsplit('.', 1)[0]}.extracted.json").write_text(
            json.dumps(inv.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\n=== {doc.source_file} ===\n{summary(inv)}")
        results.append(inv)

    if results and not args.no_excel:
        path = write_workbook(results, out / args.excel)
        print(f"\nExcel written: {path}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
