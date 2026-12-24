"""Settings from environment variables (optionally a backend/.env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]          # .../backend


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    database_url: str
    upload_dir: Path
    ocr_engine: str
    ocr_dpi: int
    ocr_enhance: bool
    max_upload_mb: int
    auth_file: Path
    session_hours: int
    cors_origins: list[str]


def load_settings() -> Settings:
    _load_dotenv(BASE_DIR / ".env")
    return Settings(
        # SQLite for development/pilot. For PostgreSQL later, e.g.
        # postgresql+psycopg://user:pass@localhost:5432/invoiceiq
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{(BASE_DIR / 'invoiceiq.db').as_posix()}"),
        upload_dir=Path(os.getenv("UPLOAD_DIR", str(BASE_DIR / "uploads"))),
        ocr_engine=os.getenv("OCR_ENGINE", "paddleocr"),
        ocr_dpi=int(os.getenv("OCR_DPI", "200")),
        ocr_enhance=os.getenv("OCR_ENHANCE", "0").lower() in ("1", "true", "yes"),
        max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "20")),
        auth_file=Path(os.getenv("AUTH_FILE", str(BASE_DIR / "auth.json"))),     # exists => password protection is ON
        session_hours=int(os.getenv("SESSION_HOURS", "168")),
        cors_origins=[o.strip() for o in os.getenv(
            "CORS_ORIGINS", "http://localhost:5173,http://localhost:3000").split(",") if o.strip()],
    )


settings = load_settings()
