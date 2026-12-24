"""Point the app at a throw-away SQLite DB + upload dir BEFORE it is imported."""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="invoiceiq_test_")
# Set TEST_DATABASE_URL to run the whole suite against PostgreSQL; default is a throw-away SQLite file.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
os.environ["AUTH_FILE"] = f"{_tmp}/auth.json"          # absent = open; test_auth.py creates it on demand
