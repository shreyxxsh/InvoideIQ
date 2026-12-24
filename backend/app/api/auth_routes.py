from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core import auth
from app.core.config import settings

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginBody(BaseModel):
    password: str = Field(max_length=200)


@router.get("/status")
def status(request: Request):
    return {"auth_required": auth.enabled(), "authenticated": auth.authenticated(request)}


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    if not auth.enabled():
        return {"ok": True}
    client = request.client.host if request.client else "unknown"
    wait = auth.locked_for(client)
    if wait:
        raise HTTPException(429, f"Too many wrong passwords. Try again in {wait} seconds.", headers={"Retry-After": str(wait)})
    if not auth.check_password(body.password, auth._load()["password_hash"]):
        auth.record_failure(client)
        raise HTTPException(401, "Wrong password.")
    auth.record_success(client)
    response.set_cookie(auth.COOKIE, auth.make_token(), max_age=settings.session_hours * 3600,
                        httponly=True, samesite="lax", path="/")          # not 'secure': this is plain http on a LAN
    return {"ok": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}
