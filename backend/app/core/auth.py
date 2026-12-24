"""One shared password for a single-shop install (NOT per-user accounts).

* The password is stored only as a salted PBKDF2 hash in backend/auth.json (created by tools/set_password.py).
  If that file does not exist the app is open, exactly as before - so localhost-only use needs no setup.
* A successful login sets a signed, expiring, HttpOnly cookie. Changing the password invalidates every session.
* Wrong passwords are rate limited per client address.
Only the standard library is used (no compiled password-hashing packages).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, Request

from app.core.config import settings

COOKIE = "invoiceiq_session"
ITERATIONS = 600_000                       # PBKDF2-HMAC-SHA256 (OWASP guidance)
MAX_FREE_FAILURES = 5                      # then a growing lock-out: 30 s, 60 s, 120 s ... up to 15 min
_now = time.time                           # replaceable in tests

_b64 = lambda b: base64.b64encode(b).decode()                                          # noqa: E731
_unb64 = lambda s: base64.b64decode(s.encode())                                        # noqa: E731


# ---- password hashing ------------------------------------------------------------------------------------
def hash_password(password: str, iterations: int = ITERATIONS) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64(salt)}${_b64(dk)}"


def check_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, want = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), _unb64(salt), int(iters))
        return hmac.compare_digest(dk, _unb64(want))
    except (ValueError, TypeError):
        return False


# ---- the auth file (re-read when it changes, so a new password applies without a restart) --------------------------
_cache: dict = {"mtime": None, "data": None}


def _load() -> Optional[dict]:
    p: Path = settings.auth_file
    try:
        m = p.stat().st_mtime_ns
    except FileNotFoundError:
        _cache.update(mtime=None, data=None)
        return None
    if _cache["mtime"] != m:
        _cache.update(mtime=m, data=json.loads(p.read_text(encoding="utf-8")))
    return _cache["data"]


def enabled() -> bool:
    return _load() is not None


def set_password(path: Path, password: str) -> None:
    data = {"password_hash": hash_password(password), "secret": secrets.token_hex(32),     # new secret = old sessions die
            "updated": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def remove_password(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


# ---- session tokens: "<expiry>.<nonce>.<hmac>" ---------------------------------------------------------------------------
def _sign(payload: str, secret: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_token() -> str:
    data = _load()
    payload = f"{int(_now() + settings.session_hours * 3600)}.{secrets.token_hex(8)}"
    return f"{payload}.{_sign(payload, data['secret'])}"


def valid_token(token: Optional[str]) -> bool:
    data = _load()
    if not data or not token:
        return False
    try:
        exp, nonce, sig = token.split(".")
        return hmac.compare_digest(sig, _sign(f"{exp}.{nonce}", data["secret"])) and int(exp) > _now()
    except ValueError:
        return False


# ---- rate limiting of wrong passwords ------------------------------------------------------------------------------------
_failures: dict[str, tuple[int, float]] = {}      # client -> (consecutive failures, locked until)


def locked_for(client: str) -> int:
    _, until = _failures.get(client, (0, 0.0))
    return max(0, int(until - _now() + 0.999))


def record_failure(client: str) -> None:
    n, _ = _failures.get(client, (0, 0.0))
    n += 1
    lock = min(900, 30 * 2 ** (n - MAX_FREE_FAILURES)) if n >= MAX_FREE_FAILURES else 0
    _failures[client] = (n, _now() + lock)


def record_success(client: str) -> None:
    _failures.pop(client, None)


# ---- FastAPI dependency ----------------------------------------------------------------------------------------------------
def authenticated(request: Request) -> bool:
    return (not enabled()) or valid_token(request.cookies.get(COOKIE))


def require_auth(request: Request) -> None:
    if not authenticated(request):
        raise HTTPException(401, "Login required.")
