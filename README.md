# InvoiceIQ

AI-powered invoice data extraction (PDF/JPG/PNG -> OCR -> structured data -> Excel).

## Status
- **Milestone 1 - Working OCR engine: done**
- **Milestone 2 - Rule-based extraction + validation + Excel export: done** (see below)
- **Milestone 3 - SQLite database + FastAPI backend: done** (see below)
- Next: React review screen (side-by-side original + editable fields), then PostgreSQL migration

## Setup (Windows, PowerShell)
```powershell
cd InvoiceIQ\backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install paddlepaddle        # CPU build; install BEFORE paddleocr
pip install paddleocr
pip install PyMuPDF opencv-python numpy pytest reportlab
```
(or `pip install -r requirements.txt`). The first OCR run downloads models (~tens of MB), so it needs internet once.

## Try it
```powershell
python tools\make_sample_invoices.py        # optional: samples are already included; add --force to regenerate
python ocr_cli.py ..\sample_invoices\digital_invoice.pdf     # instant: embedded text, no OCR
python ocr_cli.py ..\sample_invoices\scanned_invoice.jpg --debug   # real OCR + boxes image
python ocr_cli.py ..\sample_invoices -o output                # whole folder
python -m pytest -q
```
Outputs go to `backend/output/<name>.json` (pages, lines, bounding boxes, confidence, sha256, warnings) and `<name>.txt`.

## How it works
Per PDF page: embedded text layer present -> extract directly (exact, fast); otherwise render at 200 DPI -> OpenCV preprocess (resize, deskew, denoise, CLAHE) -> PaddleOCR. Images always go through preprocess + OCR. Digital and OCR pages share one JSON schema; box coordinates are pixels at the page's recorded DPI.

Useful flags: `--force-ocr` (OCR even digital PDFs, for comparison), `--no-preprocess` (measure the effect of preprocessing), `--debug` (boxes coloured green/orange/red by confidence), `--dpi`, `--lang`.

## Notes
- Rupee symbol: OCR may misread "₹" - Milestone 2 normalises it.
- Bounding boxes from OCR are in the *preprocessed* image space (after deskew/resize).
- The OCR engine sits behind `OCREngine` (`app/services/ocr_engine.py`), so other engines can be added for comparison.


## Milestone 2: extraction, validation, Excel
```powershell
python -m pip install openpyxl                      # new dependency
python invoice_cli.py ..\sample_invoices\greenmart_digital_invoice.pdf
python invoice_cli.py ..\real_invoices -o output_real           # folder -> one invoices.xlsx
python invoice_cli.py output\scanned_invoice.json               # re-extract from saved OCR, no OCR re-run
python invoice_cli.py file.pdf --engine rapidocr                 # optional faster engine (see below)
```
Per invoice it writes `<name>.json` (OCR), `<name>.txt`, `<name>.extracted.json` (fields + line items + confidence + issues) and one combined `invoices.xlsx` with three sheets: **Invoices**, **Line Items**, **Review Flags** (the 'Items Total' / 'diff' / 'Line Check' columns are live formulas).

Extracted: invoice no, date (day-first, stored ISO), supplier/customer name, supplier/customer GSTIN (format + checksum), subtotal, discount, CGST/SGST/IGST, tax, grand total, round-off, final total, and per line: description, HSN/SAC, qty, UoM, MRP, rate, discount, taxable value, tax rate, CGST/SGST/IGST, total. Values that were calculated rather than read are marked `derived`.

Validation flags: missing required fields, low OCR confidence, invalid GSTIN/checksum, line arithmetic (taxable + tax = total, qty x rate), line sums vs subtotal/total, subtotal + tax vs grand total, round-off, CGST vs SGST, and **very low-resolution source images** (under about 1000 px on the long side). Any error/warning sets `needs_review`.

Notes
- Sample/template invoices often use dummy GSTINs, so checksum warnings on them are expected.
- Optional engine: `python -m pip install rapidocr-onnxruntime` then `--engine rapidocr`. Fast and light, but it drops spaces inside text (the extractor compensates for names/descriptions); PaddleOCR gives cleaner text.
- Known limits: layouts with no table header row, line items split across two header-less pages, and customer/supplier detection on unusual layouts are the places to expect misses. Send me failing `.txt`/`.json` outputs and I'll extend the rules.


## Milestone 3: API + database (SQLite for now)
```powershell
python -m pip install fastapi "uvicorn[standard]" sqlalchemy python-multipart httpx   # or: pip install -r requirements.txt
python -m uvicorn app.main:app            # from backend/ ; no --reload (it reloads the OCR models)
```
Open **http://127.0.0.1:8000/docs** - an interactive page where you can upload invoices and try every endpoint without any frontend. The database file `backend/invoiceiq.db` is created on first start; uploads are kept in `backend/uploads/`.

Typical flow: **upload** (many files at once; OCR runs in the background) -> poll **GET /api/invoices/{id}** until `processing_status` leaves `processing` -> **PATCH** corrections -> **POST .../verify** -> **GET /api/export/excel**.

| Endpoint | Purpose |
|---|---|
| `POST /api/invoices/upload` | one or many files; exact duplicate files are detected by SHA-256 and not re-processed |
| `GET /api/invoices` | history; filters `status`, `q` (search), `supplier`, `date_from/date_to`, `needs_review`, paging |
| `GET /api/invoices/{id}` | full record: fields, line items, issues, per-field confidence/method/bbox |
| `PATCH /api/invoices/{id}` | human corrections (send only changed fields; `items` replaces the line items); re-validates; every change is logged in `field_corrections` |
| `POST /api/invoices/{id}/verify` | human sign-off (blocked while required fields are missing, unless `force=true`) |
| `POST /api/invoices/{id}/reprocess` | re-run OCR/extraction (discards corrections; verified invoices need `force=true`) |
| `DELETE /api/invoices/{id}` | remove record + stored file |
| `GET /api/invoices/{id}/file`, `/pages/{n}/image` | original file / PNG of a page for the review screen |
| `GET /api/reports/summary` | purchases by supplier, by month, GST by rate (verified invoices only unless `include_unverified=true`) |
| `GET /api/export/excel` | workbook: Invoices, Line Items, Review Flags + Supplier / Monthly / GST-by-Rate summary sheets (live formulas) |

Statuses: `processing` -> `needs_review` (issues found) or `ready` (clean) -> `verified` (human signed off) ; `failed` (message in `error_message`). Editing a verified invoice sends it back for re-verification.

Possible duplicates (same invoice number + same supplier, different file) are flagged on the later upload and listed in its issues.

Accuracy measurement: `invoices.original_extraction` keeps the untouched machine output and `field_corrections` records every human change, so field-level accuracy = fields never corrected / fields extracted.

### Moving to PostgreSQL later
Only `DATABASE_URL` changes (`postgresql+psycopg://user:pass@host/db`, plus `pip install "psycopg[binary]"`). The models use portable types only (UUID, Numeric, JSON), and reports are computed in Python, so no SQL needs rewriting. When we move: add Alembic migrations. Until then `create_all` only creates missing tables - if the schema changes during development, delete `invoiceiq.db`. SQLite stores money as floating point; PostgreSQL will store exact decimals.

Notes: no login yet (fine for a one-shop pilot on one machine; add auth before exposing it to a network). OCR processes one document at a time.
