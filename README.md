# InvoiceIQ

**Turn purchase invoices into clean Excel records — without typing them in.**
Upload a PDF or a photo of a supplier bill; InvoiceIQ reads it, pulls out the supplier, invoice number, date,
GST/tax, totals and line items, checks the arithmetic, and lets a person confirm or correct the result before
anything is saved. Built for small shops (kirana, hardware, medical stores) that currently re-type bills into Excel.

> Status: working end to end and tested on synthetic invoices and public receipt datasets.
> It has **not yet been measured on real Indian GST invoices** — see [Accuracy](#accuracy) for what is and isn't known.

## What it does
- **Upload** many PDFs/JPGs/PNGs at once (a photo from a phone works). Digital PDFs are read directly; scans and photos go through OCR.
- **Extract** invoice number, date, supplier/customer and GSTIN (with checksum validation), subtotal, CGST/SGST/IGST, discount,
  round-off, total, and line items (description, HSN, qty, rate, tax, amount). Handles invoice tables *and* thermal receipts.
- **Validate** automatically: line and total arithmetic, GSTIN checksum, missing fields, low OCR confidence, very low-resolution
  images, and duplicates (same file, or same invoice number from the same supplier).
- **Review** side by side: the original page with boxes drawn around where each value was read, next to editable fields. Low-confidence
  values are highlighted. Every correction is stored.
- **Report & export**: Excel workbook (invoices, line items, review flags, supplier / monthly / GST-by-rate summaries with live formulas),
  a purchase-summary page, and an **accuracy report** that compares the machine's answers with what the user verified.
- **Run it anywhere simple**: one-click start on a Windows PC (SQLite, no database server), optional PostgreSQL, optional shared
  password so phones on the shop's Wi-Fi can use it.

## How it works
```
 PDF / photo ──► page rendering & light preprocessing (resize, deskew)
                      │            digital PDFs skip OCR and use the embedded text
                      ▼
                OCR engine (PaddleOCR; RapidOCR optional) ── text + boxes + confidence
                      ▼
        rule-based extraction (labels, table columns, receipt-line patterns) ── no LLM, fully explainable
                      ▼
        validation (arithmetic, GSTIN checksum, confidence, duplicates) ──► SQLite / PostgreSQL
                      ▼
        FastAPI ◄──► React review screen (verify / correct) ──► Excel, reports, accuracy
```
Design choices worth knowing: rules before any LLM (predictable and testable); a human verifies every invoice (no silent guesses —
values the system had to guess, such as a lost decimal point, are flagged); every correction is kept as labelled data for measuring and improving accuracy.

## Project layout
```
backend/                FastAPI app (Python)
  app/api/              HTTP routes: invoices, reports/export, login
  app/core/             settings, shared-password auth
  app/database/         engine, sessions, migration runner      app/models/   tables
  app/services/         OCR engines, PDF/image handling, extraction, validation, reports, Excel
  alembic/              database migrations                     docs/         PostgreSQL guide
  tests/  tools/        automated tests; scorers, sample generators, data-copy and password tools
frontend/               React + Vite + Tailwind review screen
sample_invoices/        small sample set used by tests and demos
start_invoiceiq.bat     one-click start (this PC only)          start_invoiceiq_wifi.bat   same, for phones on the Wi-Fi
```

## Getting started (Windows)
Needs Python 3.10–3.12 and Node 18+. Details and troubleshooting: **[QUICKSTART.md](QUICKSTART.md)**.
```powershell
cd backend
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-ocr.txt
cd ..\frontend
npm.cmd install            # use npm.cmd if PowerShell blocks npm
npm.cmd run build
cd ..
start_invoiceiq.bat        # opens http://127.0.0.1:8000
```
Then drop `sample_invoices\greenmart_digital_invoice.pdf` onto the page. Demo data: `python tools\seed_demo.py --verify` (server running).
The first scan takes about a minute while PaddleOCR loads its models. API docs: `http://127.0.0.1:8000/docs`.

For development run the API (`python -m uvicorn app.main:app`) and the UI (`npm.cmd run dev`, http://localhost:5173) in two terminals.

## Configuration
Optional `backend/.env` (copy [`backend/.env.example`](backend/.env.example)):

| Setting | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | SQLite file `backend/invoiceiq.db` | PostgreSQL: see [docs/POSTGRESQL.md](backend/docs/POSTGRESQL.md) |
| `OCR_ENGINE` | `paddleocr` | or `rapidocr` (faster, lighter, drops spaces inside words) |
| `OCR_DPI`, `OCR_ENHANCE` | `200`, `0` | scan render resolution; denoise/contrast boost (off: it erased decimal points on receipts) |
| `MAX_UPLOAD_MB`, `SESSION_HOURS` | `20`, `168` | upload limit; login lifetime |

**Security.** With no password set, the app only listens on this PC. To let phones on the shop's Wi-Fi in, run
`python tools\set_password.py`, then `start_invoiceiq_wifi.bat` (it refuses to start without a password). It is one shared password,
not per-user accounts, over plain http — fine on your own Wi-Fi, **not** for the internet.

## Testing
```powershell
cd backend
venv\Scripts\python.exe -m pip install -r requirements-dev.txt
python -m pytest -q          # 100+ tests; also runs on PostgreSQL via TEST_DATABASE_URL
ruff check .
```
Continuous integration (GitHub Actions) runs lint and tests for the backend and a production build of the frontend on every push.

## Accuracy
Measured so far, honestly:

| Field | Original extractor | Current |
|---|---|---|
| Shop/supplier name — exact (close match) | 23% (28%) | 58% (71%) |
| Date | 68% | 88% |
| Total | 23% | 75% |

*65 retail receipts from the public [SROIE](https://rrc.cvc.uab.es/?ch=13) dataset that were not used while developing the rules; OCR by RapidOCR.*
These are **Malaysian thermal receipts, not Indian GST invoices**, and name errors are partly ambiguous labels (a shop's trading name vs. its
legal "Sdn Bhd" name). Line items were only checked on six receipts. PaddleOCR (the default engine) has not been scored on that sample.
Reproduce with `tools/evaluate_sroie.py` (needs the dataset) and `tools/evaluate_receipts.py`.
The in-app **Reports → Extraction accuracy** page computes the same kind of numbers from invoices you verify.

## Known limits / roadmap
- Needs a pilot on real supplier invoices (Indian GST layouts, phone photos) — the next step; a synthetic GST test set is planned.
- Very low-resolution photos (under about 1000 px wide) cannot be read reliably; the app says so instead of guessing.
- One shared password, no per-shop accounts or hosting yet (an `owner_id` column is reserved for it).
- Extra fields for medical stores (batch number, expiry) are not extracted yet.

Test fixtures contain the OCR text of six public SROIE receipts; the sample invoices are synthetic.
