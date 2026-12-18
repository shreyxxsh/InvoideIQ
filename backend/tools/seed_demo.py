"""Load the bundled sample invoices into a RUNNING InvoiceIQ server (demo data).

    python tools/seed_demo.py                 # upload + wait for OCR
    python tools/seed_demo.py --verify        # ...and mark them verified, so Reports show numbers
    python tools/seed_demo.py --url http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

SAMPLES = Path(__file__).resolve().parents[2] / "sample_invoices"
FILES = ["greenmart_digital_invoice.pdf", "digital_invoice.pdf", "scanned_invoice.jpg"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--verify", action="store_true", help="mark the uploaded invoices as verified")
    ap.add_argument("--timeout", type=int, default=300, help="seconds to wait for OCR per invoice")
    args = ap.parse_args()

    with httpx.Client(base_url=args.url.rstrip("/") + "/api", timeout=120) as c:
        try:
            c.get("/health").raise_for_status()
        except httpx.HTTPError as exc:
            print(f"Cannot reach the server at {args.url}. Start it first (start_invoiceiq.bat). ({exc})")
            return 1
        ids: list[tuple[str, str]] = []
        for name in FILES:
            path = SAMPLES / name
            if not path.is_file():
                print(f"skip {name}: not found in {SAMPLES}")
                continue
            res = c.post("/invoices/upload", files=[("files", (name, path.read_bytes()))]).json()[0]
            print(f"{name}: {res['status']}" + (f" - {res['message']}" if res.get("message") else ""))
            if res.get("id"):
                ids.append((name, res["id"]))
        for name, iid in ids:
            deadline = time.time() + args.timeout
            while True:
                inv = c.get(f"/invoices/{iid}").json()
                if inv["processing_status"] != "processing" or time.time() > deadline:
                    break
                time.sleep(2)
            line = f"  {name}: {inv['processing_status']}  no={inv['invoice_number']}  total={inv['total_amount']}"
            if inv["processing_status"] == "failed":
                line += f"  ({inv['error_message']})"
            print(line)
            if inv.get("duplicate_of_id"):      # same invoice as an earlier upload: never count it twice
                print("  -> flagged as a duplicate of another invoice; left unverified")
            elif args.verify and inv["processing_status"] in ("needs_review", "ready"):
                v = c.post(f"/invoices/{iid}/verify")
                print("  -> verified" if v.is_success else f"  -> could not verify: {v.json().get('detail')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
