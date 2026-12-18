# InvoiceIQ - quick start

## Everyday use
Double-click **`start_invoiceiq.bat`** in the project folder. It starts the backend, builds the web app the first
time, and opens **http://127.0.0.1:8000/**. Close the window (or Ctrl+C) to stop it.

Everything is served from that one address: the app at `/`, the API docs at `/docs`.
Data lives in `backend\invoiceiq.db` (database) and `backend\uploads\` (the invoice files) - back these up.

## Demo data
With the server running, in a second terminal (venv activated, inside `backend`):
```
python tools\seed_demo.py --verify
```
This uploads the three sample invoices and marks them verified, so the **Reports** page has numbers to show.

## First-time setup (once per PC)
1. Python 3.10-3.12 and Node 18+ (LTS) installed.
2. In `backend`: create the venv and install packages (`python -m venv venv`, activate it,
   `python -m pip install -r requirements.txt`, plus PaddleOCR - see README.md).
3. In `frontend`: `npm.cmd install`. The provided `package.json` uses WebAssembly builds of Rollup and esbuild
   (`overrides`), because this PC's Application Control blocks their compiled files.

## Development mode (live reload of the web app)
Terminal 1 (backend, venv active): `python -m uvicorn app.main:app`
Terminal 2 (frontend): `npm.cmd run dev` -> http://localhost:5173
After changing frontend code for everyday use, rebuild: `npm.cmd run build` (inside `frontend`).

## If something goes wrong
- **"running scripts is disabled" for npm** -> use `npm.cmd`, not `npm`.
- **"Application Control policy has blocked this file"** -> note the file path in the message. For Python packages
  reinstall that package from source (`--no-binary <name>`); for Node it is a native file: tell me which one.
- **Page is blank or says the API is unreachable** -> is the backend window still running? Check
  http://127.0.0.1:8000/api/health.
- **First upload is slow** -> PaddleOCR loads its models on first use (about a minute); later uploads are faster.
- **An invoice is stuck on "processing"** -> restart the server; interrupted invoices are marked failed and can be
  reprocessed from the review screen.
