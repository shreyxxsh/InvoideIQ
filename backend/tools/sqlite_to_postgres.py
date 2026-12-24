"""Copy an existing InvoiceIQ SQLite database into PostgreSQL (or any SQLAlchemy URL).

    python tools/sqlite_to_postgres.py --sqlite invoiceiq.db --target postgresql+psycopg://user:pass@localhost/invoiceiq

The target database must already exist (empty). The schema is created with the migrations, then every table
is copied in foreign-key order and row counts are compared. The uploaded invoice files are NOT moved: the
database stores their paths, so keep the uploads folder where it is. Re-run with --wipe to replace data
already copied into the target.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sqlite", required=True, help="path to the SQLite database file (e.g. backend/invoiceiq.db)")
    ap.add_argument("--target", required=True, help="SQLAlchemy URL of the empty target database")
    ap.add_argument("--wipe", action="store_true", help="delete existing rows in the target first")
    args = ap.parse_args()

    src_path = Path(args.sqlite)
    if not src_path.is_file():
        print(f"SQLite file not found: {src_path}")
        return 2
    os.environ["DATABASE_URL"] = args.target        # must be set BEFORE the app modules are imported
    sys.path.insert(0, str(BACKEND))

    from sqlalchemy import DateTime, create_engine, delete, func, inspect, insert, select, update

    from app.database.connection import Base, engine, init_db
    from app.models import Invoice  # noqa: F401  (registers all tables)

    init_db()                                         # create / upgrade the schema on the target
    src = create_engine(f"sqlite:///{src_path.resolve().as_posix()}")
    src_cols = {t: {c["name"] for c in inspect(src).get_columns(t)} for t in inspect(src).get_table_names()}
    tables = list(Base.metadata.sorted_tables)        # parents before children

    with src.connect() as sc, engine.begin() as tc:
        existing = tc.scalar(select(func.count()).select_from(Invoice.__table__)) or 0
        if existing and not args.wipe:
            print(f"The target already holds {existing} invoice(s). Use --wipe to replace them.")
            return 1
        if args.wipe:
            for t in reversed(tables):
                tc.execute(delete(t))
        for t in tables:
            cols = [c for c in t.c if c.name in src_cols.get(t.name, set())]
            if not cols:
                print(f"{t.name:18} (not in the SQLite file, skipped)")
                continue
            rows = [dict(r) for r in sc.execute(select(*cols)).mappings()]
            for r in rows:                            # SQLite hands back naive datetimes; they were stored as UTC
                for c in cols:
                    if isinstance(c.type, DateTime) and r[c.name] is not None and r[c.name].tzinfo is None:
                        r[c.name] = r[c.name].replace(tzinfo=timezone.utc)
            dup = {}
            if t.name == "invoices":                  # self reference: insert first, link afterwards
                dup = {r["id"]: r["duplicate_of_id"] for r in rows if r.get("duplicate_of_id")}
                for r in rows:
                    r["duplicate_of_id"] = None
            for i in range(0, len(rows), 500):
                tc.execute(insert(t), rows[i:i + 500])
            for rid, other in dup.items():
                tc.execute(update(t).where(t.c.id == rid).values(duplicate_of_id=other))
            n_target = tc.scalar(select(func.count()).select_from(t))
            status = "OK" if n_target == len(rows) else "MISMATCH"
            print(f"{t.name:18} {len(rows):6} rows copied, target now has {n_target}  [{status}]")
            if status != "OK":
                raise SystemExit("Row counts differ - nothing was committed.")
    print("Done. Set DATABASE_URL to the target and start the app.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
