from datetime import datetime, timezone
from fastapi import Depends, HTTPException, status, Cookie
from sqlalchemy.orm import Session, joinedload
from typing import Optional
from .database import get_db
from .models import ApiKey, User, UserSession
from .auth import decode_token
from .api_keys import digest, presented_key


def get_current_user(
    candlr_token: Optional[str] = Cookie(default=None),
    api_key: Optional[str] = Depends(presented_key),
    db: Session = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
    )
    # A presented key decides on its own: a bad one is not rescued by a cookie.
    if api_key:
        row = db.get(ApiKey, digest(api_key))
        user = db.get(User, row.user_id) if row else None
        if user is None:
            raise credentials_exception
        return user
    if not candlr_token:
        raise credentials_exception
    decoded = decode_token(candlr_token)
    if decoded is None:
        raise credentials_exception
    user_id, jti = decoded
    session = (
        db.query(UserSession)
        .options(joinedload(UserSession.user))
        .filter(
            UserSession.jti == jti,
            UserSession.user_id == user_id,
            UserSession.expires_at > datetime.now(timezone.utc),
        )
        .first()
    )
    if session is None:
        raise credentials_exception
    return session.user


def get_admin_user(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin required")
    return current_user
