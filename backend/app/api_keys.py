"""API keys: sent as `Authorization: Bearer <key>` or `X-API-Key: <key>`.

X-API-Key exists for clients behind a proxy that uses Authorization itself.
"""
import hashlib
from typing import Optional

from fastapi import Header

PREFIX = "cnd_"


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def presented_key(
    x_api_key: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
) -> Optional[str]:
    if x_api_key:
        return x_api_key
    scheme, _, value = (authorization or "").partition(" ")
    if scheme.lower() == "bearer" and value.startswith(PREFIX):
        return value
    return None
