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


def alembic_config():
    from alembic.config import Config
    from app.core.config import BASE_DIR
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "alembic"))    # absolute: works from any folder
    return cfg


def init_db() -> None:
    """Bring the database to the latest schema using the Alembic migrations (safe to call on every start).

    A database created by the older create_all() code has tables but no alembic_version table: it already
    has the 0001 schema, so it is stamped as such and then upgraded."""
    from alembic import command
    from sqlalchemy import inspect

    from app import models  # noqa: F401  (register tables)
    cfg = alembic_config()
    insp = inspect(engine)
    if insp.has_table("invoices") and not insp.has_table("alembic_version"):
        command.stamp(cfg, "0001")
    command.upgrade(cfg, "head")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
