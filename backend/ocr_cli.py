"""InvoiceIQ - Milestone 1: standalone OCR program.

Usage:
    python ocr_cli.py invoice.pdf
    python ocr_cli.py scan.jpg --debug
    python ocr_cli.py ../sample_invoices --output-dir output
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from app.services.cli_utils import collect_files, save_ocr_outputs
from app.services.invoice_pipeline import SUPPORTED_EXTENSIONS, process_document
from app.services.ocr_engine import get_engine
from app.services.ocr_types import InvoiceProcessingError


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Extract text from invoice PDFs/images.")
    ap.add_argument("inputs", nargs="+", help="invoice file(s) or folder(s)")
    ap.add_argument("-o", "--output-dir", default="output", help="where to save .json/.txt (default: output)")
    ap.add_argument("--dpi", type=int, default=200, help="render DPI for scanned PDF pages (default 200)")
    ap.add_argument("--lang", default="en", help="PaddleOCR language (default en)")
    ap.add_argument("--no-preprocess", action="store_true", help="skip OpenCV preprocessing (resize/deskew)")
    ap.add_argument("--enhance", action="store_true",
                    help="also denoise + boost contrast (can erase decimal points on thermal receipts; faded scans only)")
    ap.add_argument("--force-ocr", action="store_true", help="OCR PDFs even if they have embedded text")
    ap.add_argument("--debug", action="store_true", help="save images with OCR boxes drawn (colour = confidence)")
    ap.add_argument("--quiet", action="store_true", help="do not print extracted text")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    files = collect_files(args.inputs, SUPPORTED_EXTENSIONS)
    if not files:
        print("No supported files found.", file=sys.stderr)
        return 2

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    engine = None  # created once, only if a document needs OCR

    def engine_factory():
        nonlocal engine
        if engine is None:
            logging.info("Loading OCR engine (first run downloads models)...")
            engine = get_engine("paddleocr", args.lang)
        return engine

    failures = 0
    for f in files:
        try:
            result = process_document(
                f, engine_factory, dpi=args.dpi, preprocess=not args.no_preprocess, enhance=args.enhance,
                force_ocr=args.force_ocr,
                debug_dir=(out_dir / "debug") if args.debug else None)
        except InvoiceProcessingError as exc:
            failures += 1
            print(f"[FAILED] {f.name}: {exc}", file=sys.stderr)
            continue
        except Exception:
            failures += 1
            logging.exception("Unexpected error processing %s", f.name)
            continue

        json_path, txt_path = save_ocr_outputs(result, f.stem, out_dir)

        methods = ", ".join(f"p{p.page}={p.method}" for p in result.pages)
        print(f"\n=== {f.name} | {result.num_pages} page(s) | {methods} | "
              f"{result.processing_time_s}s ===")
        for w in result.warnings:
            print(f"[WARNING] {w}")
        if not args.quiet:
            print(result.full_text)
        print(f"Saved: {json_path}  and  {txt_path}")

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
