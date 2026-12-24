import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.database.connection import Base, engine, init_db
from app import models  # noqa: F401


def test_migrations_create_exactly_the_schema_the_models_describe():
    """Fails when someone changes a model but forgets `alembic revision --autogenerate`."""
    init_db()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": False, "compare_server_default": False})
        assert compare_metadata(ctx, Base.metadata) == []


def test_init_db_is_idempotent():
    init_db()
    init_db()


def test_database_made_by_the_old_create_all_code_is_adopted_and_upgraded(tmp_path):
    """Existing pilot databases have tables but no alembic_version: they must keep their data."""
    db = tmp_path / "legacy.db"
    code = f'''
import os, sys
sys.path.insert(0, {str(ROOT)!r})
from sqlalchemy import text, inspect
from alembic import command
from app.database.connection import engine, alembic_config, init_db
cfg = alembic_config()
command.upgrade(cfg, "0001")                                   # the schema the old create_all() produced
with engine.begin() as c:
    c.execute(text("INSERT INTO invoices (id, source_file, file_path, file_sha256, processing_status, issues, field_meta, created_at, updated_at) "
                   "VALUES ('00000000000000000000000000000001', 'old.pdf', '/x/old.pdf', 'abc', 'verified', '[]', '{{}}', '2026-01-01', '2026-01-01')"))
    c.execute(text("DROP TABLE alembic_version"))                # what a pre-Alembic database looks like
init_db()
cols = {{c["name"] for c in inspect(engine).get_columns("invoices")}}
with engine.connect() as c:
    version = c.execute(text("SELECT version_num FROM alembic_version")).scalar()
    n = c.execute(text("SELECT COUNT(*) FROM invoices WHERE source_file = 'old.pdf'")).scalar()
print("RESULT", "owner_id" in cols, version, n)
'''
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=ROOT)
    assert "RESULT True 0002 1" in out.stdout, out.stdout + out.stderr
