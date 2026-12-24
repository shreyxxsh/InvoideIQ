"""Optional: copy the test SQLite database into a real PostgreSQL and compare. Skipped unless the dev
dependency `pgserver` (an embeddable PostgreSQL) and a PostgreSQL driver are installed."""
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

pgserver = pytest.importorskip("pgserver")
ROOT = Path(__file__).resolve().parents[1]


def _driver_url(d: str, db: str):
    try:
        import psycopg  # noqa: F401
        return f"postgresql+psycopg://postgres@/{db}?host={d}"
    except ImportError:
        pass
    try:
        import pg8000  # noqa: F401
        return f"postgresql+pg8000://postgres@/{db}?unix_sock={d}/.s.PGSQL.5432"
    except ImportError:
        pytest.skip("no PostgreSQL driver installed (psycopg or pg8000)")


def test_sqlite_data_can_be_copied_into_postgresql():
    url = os.environ["DATABASE_URL"]
    if not url.startswith("sqlite"):
        pytest.skip("the suite itself runs on PostgreSQL")
    sqlite_file = url.replace("sqlite:///", "")
    with sqlite3.connect(sqlite_file) as c:
        want = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("invoices", "invoice_items", "extraction_logs", "field_corrections")}
        want_total = c.execute("SELECT ROUND(SUM(total_amount), 2) FROM invoices").fetchone()[0]
    assert want["invoices"] > 0, "run after the API tests so there is data to copy"

    d = tempfile.mkdtemp(prefix="pgcopy_")
    srv = pgserver.get_server(d, cleanup_mode="delete")
    srv.psql("create database copied;")
    target = _driver_url(d, "copied")
    out = subprocess.run([sys.executable, str(ROOT / "tools" / "sqlite_to_postgres.py"), "--sqlite", sqlite_file,
                          "--target", target], capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0 and "MISMATCH" not in out.stdout, out.stdout + out.stderr

    from sqlalchemy import create_engine, text
    eng = create_engine(target)
    with eng.connect() as c:
        for t, n in want.items():
            assert c.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar() == n, t
        assert float(c.execute(text("SELECT ROUND(SUM(total_amount), 2) FROM invoices")).scalar()) == pytest.approx(want_total)
        assert c.execute(text("SELECT COUNT(*) FROM invoices WHERE duplicate_of_id IS NOT NULL")).scalar() >= 0
    again = subprocess.run([sys.executable, str(ROOT / "tools" / "sqlite_to_postgres.py"), "--sqlite", sqlite_file,
                            "--target", target], capture_output=True, text=True, cwd=ROOT)
    assert again.returncode == 1 and "--wipe" in again.stdout            # refuses to copy twice by accident
