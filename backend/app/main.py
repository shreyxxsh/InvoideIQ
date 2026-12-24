"""InvoiceIQ API.  Run from backend/:   python -m uvicorn app.main:app
Interactive docs: http://127.0.0.1:8000/docs"""
from __future__ import annotations

import logging
import mimetypes
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import update

from app.api import auth_routes, export_routes, invoice_routes
from app.core import auth
from app.core.config import BASE_DIR, settings
from app.database.connection import SessionLocal, init_db
from app.models import Invoice


log = logging.getLogger("uvicorn.error")      # shows up in the console window
# Windows can map .js to text/plain via the registry; browsers then refuse to run the app (blank page).
for _ext, _mime in ((".js", "application/javascript"), (".mjs", "application/javascript"), (".css", "text/css")):
    mimetypes.add_type(_mime, _ext)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    init_db()
    if not auth.enabled():
        log.info("No password is set: the app is open to anyone who can reach this address. "
                 "Run 'python tools\\set_password.py' before allowing other devices to connect.")
    with SessionLocal() as db:   # anything left 'processing' was interrupted by a restart
        db.execute(update(Invoice).where(Invoice.processing_status == "processing").values(
            processing_status="failed", error_message="Interrupted by a server restart. Use reprocess."))
        db.commit()
    yield


app = FastAPI(title="InvoiceIQ API", version="0.2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])
app.include_router(auth_routes.router, prefix="/api")                         # login/logout/status are open
app.include_router(invoice_routes.router, prefix="/api", dependencies=[Depends(auth.require_auth)])
app.include_router(export_routes.router, prefix="/api", dependencies=[Depends(auth.require_auth)])


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    """422 with where/why only. The default also echoes the bad input, which can't be
    serialised for values like NaN (that turned a bad request into a 500)."""
    return JSONResponse(status_code=422, content={"detail": [
        {"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]})


@app.get("/api/health", tags=["system"])
def health():
    return {"status": "ok", "database": settings.database_url.split(":", 1)[0], "ocr_engine": settings.ocr_engine,
            "auth": "required" if auth.enabled() else "off"}


# If the React app has been built (frontend/dist), serve it at / so API and UI share one port.
_dist = Path(os.getenv("FRONTEND_DIST", BASE_DIR.parent / "frontend" / "dist"))
if _dist.is_dir():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
    log.info("Serving the web app from %s", _dist)
else:
    log.warning("Web app not found at %s - only the API is available. Run 'npm.cmd run build' in the frontend folder.", _dist)
