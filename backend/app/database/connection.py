"""SQLAlchemy engine/session. Only portable column types are used in the
models, so switching to PostgreSQL is a DATABASE_URL change (+ migrations)."""
from __future__ import annotations

import warnings

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings

# SQLite stores Numeric as float; PostgreSQL will store exact decimals.
warnings.filterwarnings("ignore", message=".*does \\*not\\* support Decimal.*")

_is_sqlite = settings.database_url.startswith("sqlite")
engine = create_engine(
    settings.database_url, pool_pre_ping=True,
    connect_args={"check_same_thread": False} if _is_sqlite else {})

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")      # enforce FKs / cascades
        cur.execute("PRAGMA journal_mode=WAL")     # reads while background OCR writes
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def init_db() -> None:
    from app import models  # noqa: F401  (register tables)
    Base.metadata.create_all(engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
