"""Public capability discovery and browser-mediated native client sign-in.

The app keeps its existing revocable session cookie. SSO and 2FA take place
in the system browser; no provider redirect URI or embedded browser is needed.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..auth import create_access_token, decode_token
from ..config import settings
from ..database import get_db
from ..demo import block_in_demo
from ..dependencies import get_current_user
from ..events_logic import _today
from ..limiter import limiter
from ..models import ApiKey, DeviceAuthorization, User, UserSession
from ..api_keys import digest as api_key_digest, presented_key
from .auth import _registration_allowed, _set_auth_cookie
from .notifications import ALL_CHANNELS

router = APIRouter(prefix="/client", tags=["native clients"])
LIFETIME = timedelta(minutes=10)
ALPHABET = "BCDFGHJKLMNPQRSTVWXYZ23456789"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def now():
    return datetime.now(timezone.utc)


def aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


class StartInput(BaseModel):
    device_name: str = Field(default="Candlr Android", min_length=1, max_length=100)

    @field_validator("device_name")
    @classmethod
    def clean_name(cls, value):
        if any(ord(char) < 32 for char in value):
            raise ValueError("Enter a device name without control characters")
        value = value.strip()
        if not value:
            raise ValueError("Enter a device name without control characters")
        return value


class UserCodeInput(BaseModel):
    user_code: str = Field(min_length=8, max_length=32)

    @property
    def normalized(self):
        return self.user_code.replace("-", "").replace(" ", "").upper()


class ExchangeInput(BaseModel):
    device_code: str = Field(min_length=32, max_length=128)


@router.get("/config")
def config(db: Session = Depends(get_db)):
    return {
        "application": "candlr",
        "api_version": 1,
        "timezone": settings.timezone,
        "today": _today().isoformat(),
        "authentication": {"session_cookie": "candlr_token", "device_authorization": True, "api_key": True},
        "registration_enabled": _registration_allowed(db),
        "password_reset_enabled": bool(settings.smtp_address),
        "oidc": {"enabled": settings.oidc_enabled, "provider_name": settings.oidc_provider_name,
                 "disable_password_login": settings.oidc_disable_password_login},
        "notification_channels": ALL_CHANNELS,
        "email_available": bool(settings.smtp_address),
        "webpush_available": bool(settings.vapid_public_key and settings.vapid_private_key),
        "languages": ["en", "de", "es", "fr", "it", "pt-PT"],
        "features": ["people", "photos", "event_types", "cadence", "bulk", "data_transfer",
                     "calendar_feed", "shares", "carddav", "notifications", "two_factor", "admin", "sessions", "atomic_cards", "card_shares", "api_keys"],
    }


@router.post("/device")
@limiter.limit("10/minute")
def start(request: Request, data: StartInput, db: Session = Depends(get_db)):
    db.query(DeviceAuthorization).filter(DeviceAuthorization.expires_at <= now()).delete()
    device_code = secrets.token_urlsafe(32)
    code = "".join(secrets.choice(ALPHABET) for _ in range(10))
    db.add(DeviceAuthorization(device_hash=digest(device_code), user_hash=digest(code),
                               device_name=data.device_name, expires_at=now() + LIFETIME))
    db.commit()
    # Relative to the address entered by the user, never a request Host header
    # or SERVER_URL that might point outside this installation.
    return {"device_code": device_code, "user_code": f"{code[:5]}-{code[5:]}",
            "verification_uri": "/connect", "expires_in": int(LIFETIME.total_seconds()), "interval": 5}


def pending(db, code):
    row = db.query(DeviceAuthorization).filter(DeviceAuthorization.user_hash == digest(code)).first()
    if not row or aware(row.expires_at) <= now():
        raise HTTPException(400, "This connection code is invalid or expired")
    if row.user_id is not None:
        raise HTTPException(409, "This connection code has already been approved")
    return row


@router.post("/device/inspect")
@limiter.limit("10/minute")
def inspect(request: Request, data: UserCodeInput, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = pending(db, data.normalized)
    return {"device_name": row.device_name, "username": user.username, "expires_at": row.expires_at}


@router.post("/device/approve")
@limiter.limit("10/minute")
def approve(request: Request, data: UserCodeInput, user: User = Depends(get_current_user),
            candlr_token: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    row = pending(db, data.normalized)
    # Bind approval to the browser session so logging out or resetting the
    # password before the app exchanges the code invalidates this approval.
    decoded = decode_token(candlr_token) if candlr_token else None
    if not decoded:
        raise HTTPException(401, "Not authenticated")
    changed = db.query(DeviceAuthorization).filter(
        DeviceAuthorization.device_hash == row.device_hash, DeviceAuthorization.user_id.is_(None),
        DeviceAuthorization.expires_at > now(),
    ).update({"user_id": user.id, "approval_jti": decoded[1]}, synchronize_session=False)
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "This connection code is no longer available")
    db.commit()
    return {"ok": True}


@router.post("/device/exchange")
@limiter.limit("30/minute")
def exchange(request: Request, data: ExchangeInput, response: Response, db: Session = Depends(get_db)):
    hashed = digest(data.device_code)
    row = db.get(DeviceAuthorization, hashed)
    if not row or aware(row.expires_at) <= now():
        raise HTTPException(400, "Connection expired. Start again in the app.")
    if row.user_id is None:
        response.status_code = 202
        return {"status": "authorization_pending"}
    session = db.get(UserSession, row.approval_jti)
    if not session or session.user_id != row.user_id or aware(session.expires_at) <= now():
        raise HTTPException(401, "Browser sign-in expired. Start again in the app.")
    # Consume and create the session in one transaction. Two polling workers
    # cannot both exchange the same code, even when both read it above.
    claimed = db.execute(delete(DeviceAuthorization).where(
        DeviceAuthorization.device_hash == hashed, DeviceAuthorization.expires_at > now(),
        DeviceAuthorization.user_id == row.user_id,
    ).returning(DeviceAuthorization.device_hash).execution_options(synchronize_session=False)).first()
    if not claimed:
        db.rollback()
        raise HTTPException(400, "Connection code already used")
    token, jti, expiry = create_access_token(row.user_id, remember=True)
    db.add(UserSession(jti=jti, user_id=row.user_id, expires_at=expiry, remember=True, device_name=row.device_name))
    db.commit()
    _set_auth_cookie(response, token, remember=True)
    return {"status": "authorized"}


@router.get("/sessions", dependencies=[block_in_demo])
def sessions(user: User = Depends(get_current_user), candlr_token: str | None = Cookie(default=None),
             api_key: str | None = Depends(presented_key), db: Session = Depends(get_db)):
    used = api_key_digest(api_key) if api_key else None
    decoded = decode_token(candlr_token) if candlr_token else None
    rows = db.query(UserSession).filter(UserSession.user_id == user.id, UserSession.expires_at > now()).all()
    keys = db.query(ApiKey).filter(ApiKey.user_id == user.id).all()
    return [{"id": digest(row.jti), "device_name": row.device_name, "expires_at": row.expires_at,
             "remember": row.remember, "current": bool(not used and decoded and decoded[1] == row.jti)}
            for row in rows] + [
            {"id": row.key_hash, "device_name": row.name, "expires_at": None,
             "remember": True, "current": row.key_hash == used} for row in keys]


@router.delete("/sessions/{session_id}", status_code=204, dependencies=[block_in_demo])
def revoke(session_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(UserSession).filter(UserSession.user_id == user.id).all()
    row = next((row for row in rows if secrets.compare_digest(digest(row.jti), session_id)), None)
    if not row:
        keys = db.query(ApiKey).filter(ApiKey.user_id == user.id).all()
        row = next((key for key in keys if secrets.compare_digest(key.key_hash, session_id)), None)
    if not row:
        raise HTTPException(404, "Session not found")
    db.delete(row)
    db.commit()
