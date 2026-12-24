import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import auth
from app.core.config import settings
from app.main import app

PW = "correct horse battery"


@pytest.fixture()
def client():
    path = settings.auth_file
    auth.remove_password(path)
    auth._failures.clear()
    with TestClient(app) as c:
        yield c
    auth.remove_password(path)
    auth._failures.clear()


def enable(pw=PW):
    auth.set_password(settings.auth_file, pw)


def login(c, pw=PW):
    return c.post("/api/auth/login", json={"password": pw})


def test_open_by_default_so_localhost_use_needs_no_setup(client):
    assert client.get("/api/invoices").status_code == 200
    assert client.get("/api/auth/status").json() == {"auth_required": False, "authenticated": True}
    assert client.get("/api/health").json()["auth"] == "off"


def test_everything_except_health_and_login_is_locked_once_a_password_is_set(client):
    enable()
    assert client.get("/api/health").json()["auth"] == "required"
    assert client.get("/api/auth/status").json() == {"auth_required": True, "authenticated": False}
    for path in ("/api/invoices", "/api/reports/summary", "/api/reports/accuracy", "/api/export/excel",
                 "/api/invoices/00000000-0000-0000-0000-000000000001", "/api/invoices/00000000-0000-0000-0000-000000000001/file",
                 "/api/invoices/00000000-0000-0000-0000-000000000001/pages/1/image"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/invoices/upload", files=[("files", ("a.pdf", b"%PDF", "application/pdf"))]).status_code == 401
    assert client.patch("/api/invoices/00000000-0000-0000-0000-000000000001", json={}).status_code == 401
    assert client.delete("/api/invoices/00000000-0000-0000-0000-000000000001").status_code == 401


def test_login_logout_cycle(client):
    enable()
    assert login(client, "wrong").status_code == 401
    r = login(client)
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower()
    assert client.get("/api/invoices").status_code == 200
    assert client.get("/api/auth/status").json()["authenticated"] is True
    client.post("/api/auth/logout")
    assert client.get("/api/invoices").status_code == 401


def test_password_is_stored_only_as_a_salted_hash():
    enable()
    raw = settings.auth_file.read_text()
    assert PW not in raw and json.loads(raw)["password_hash"].startswith("pbkdf2_sha256$")
    enable()                                                              # same password, different salt
    assert json.loads(settings.auth_file.read_text())["password_hash"] != json.loads(raw)["password_hash"]
    auth.remove_password(settings.auth_file)


def test_wrong_passwords_are_rate_limited_then_recover(client, monkeypatch):
    enable()
    t = [1000.0]
    monkeypatch.setattr(auth, "_now", lambda: t[0])
    for _ in range(auth.MAX_FREE_FAILURES):
        assert login(client, "nope").status_code == 401
    r = login(client)                                                    # even the right password is refused while locked
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    t[0] += 31
    assert login(client).status_code == 200
    assert login(client, "nope").status_code == 401                      # counter was reset by the success


def test_tampered_and_expired_tokens_are_rejected(client, monkeypatch):
    enable()
    login(client)
    token = client.cookies.get(auth.COOKIE)
    exp, nonce, sig = token.split(".")
    for bad in (f"{exp}.{nonce}.{'0' * 64}", f"{int(exp) + 999999}.{nonce}.{sig}", "garbage", ""):
        client.cookies.set(auth.COOKIE, bad)
        assert client.get("/api/invoices").status_code == 401, bad
    client.cookies.set(auth.COOKIE, token)
    assert client.get("/api/invoices").status_code == 200
    monkeypatch.setattr(auth, "_now", lambda: int(exp) + 1)               # time passes: the session expires
    assert client.get("/api/invoices").status_code == 401


def test_changing_the_password_signs_everyone_out(client):
    enable()
    login(client)
    assert client.get("/api/invoices").status_code == 200
    enable("a completely new password")
    assert client.get("/api/invoices").status_code == 401
    assert login(client).status_code == 401 and login(client, "a completely new password").status_code == 200


def test_removing_the_password_opens_the_app_again(client):
    enable()
    assert client.get("/api/invoices").status_code == 401
    auth.remove_password(settings.auth_file)
    assert client.get("/api/invoices").status_code == 200


def test_set_password_tool_validates_input(monkeypatch, capsys):
    sys.path.insert(0, str(ROOT / "tools"))
    import set_password
    answers = iter(["short", ])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    assert set_password.main.__module__ == "set_password"
    monkeypatch.setattr(sys, "argv", ["set_password"])
    assert set_password.main() == 1 and "Too short" in capsys.readouterr().out
    answers = iter(["long enough pw", "long enough pw"])
    assert set_password.main() == 0 and settings.auth_file.exists()
    monkeypatch.setattr(sys, "argv", ["set_password", "--remove"])
    assert set_password.main() == 0 and not settings.auth_file.exists()
