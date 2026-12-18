"""Point the app at a throw-away SQLite DB + upload dir BEFORE it is imported."""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="invoiceiq_test_")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
