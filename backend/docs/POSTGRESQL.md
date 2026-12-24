# PostgreSQL for InvoiceIQ

InvoiceIQ runs on **SQLite by default** (one file, nothing to install) - ideal for one shop on one PC.
Use **PostgreSQL** when several people/PCs share the data, for hosted use, or for proper backups.
Switching is a settings change: the app and its tests run unchanged on both.

## 1. Install PostgreSQL (Windows)
1. Download the installer from postgresql.org (EDB "Windows x86-64"), run it, keep the defaults (port **5432**),
   and **remember the password** you set for the `postgres` user. pgAdmin is included.
2. Create a database and a user for the app - in pgAdmin's Query Tool (or `psql`) as `postgres`:
   ```sql
   CREATE USER invoiceiq WITH PASSWORD 'choose-a-password';
   CREATE DATABASE invoiceiq OWNER invoiceiq;
   ```

## 2. Install a Python driver (inside the backend venv)
```
python -m pip install alembic "psycopg[binary]"
```
If this PC's Application Control blocks psycopg's compiled files, use the pure-Python driver instead
(`python -m pip install alembic pg8000`) and write the URL with `postgresql+pg8000://` below.
Both are tested with the full test suite.

## 3. Point the app at it
Create/edit `backend\.env`:
```
DATABASE_URL=postgresql+psycopg://invoiceiq:choose-a-password@localhost:5432/invoiceiq
```
Passwords with special characters must be URL-encoded (`@` -> `%40`, `#` -> `%23`, `/` -> `%2F`).
Start the app as usual. **On startup it creates/updates all tables itself** (Alembic migrations) - there is
nothing to run by hand. `GET /api/health` shows `postgresql+...` when it is active.

## 4. Move your existing SQLite data (optional)
Stop the app, back up `invoiceiq.db`, then from `backend` with the venv active:
```
python tools\sqlite_to_postgres.py --sqlite invoiceiq.db --target postgresql+psycopg://invoiceiq:choose-a-password@localhost:5432/invoiceiq
```
It copies every table in the right order and compares row counts; it refuses to run twice by accident
(`--wipe` replaces what was copied). The invoice **files** stay in `backend\uploads` - keep that folder.

## 5. Backups
```
pg_dump -U invoiceiq -h localhost -F c -f invoiceiq_backup.dump invoiceiq
```
Back up `backend\uploads` as well (the original invoice images/PDFs). With SQLite, copy `invoiceiq.db` and `uploads`.

## For developers: changing the database schema
1. Edit the models in `app/models/`.
2. `alembic revision --autogenerate -m "describe the change"` (from `backend`), review the generated file in `alembic/versions/`.
3. The next app start applies it. `tests/test_migrations.py` fails if models and migrations disagree.

Run the whole test suite on PostgreSQL by setting `TEST_DATABASE_URL` to an empty test database.

## Troubleshooting
- **`connection refused`** - the PostgreSQL service is not running (Services -> postgresql-x64-NN), or wrong port.
- **`password authentication failed`** - wrong password in `DATABASE_URL`, or it needs URL-encoding.
- **`database "invoiceiq" does not exist`** - run the `CREATE DATABASE` step.
- **DLL load failed / Application Control** - switch to `pg8000` (step 2).
- **Back to SQLite** - delete the `DATABASE_URL` line from `.env`; the old `invoiceiq.db` is untouched.
