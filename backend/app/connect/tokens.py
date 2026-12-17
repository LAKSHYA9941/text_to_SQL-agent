from __future__ import annotations

import json
import logging
import time
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from ..config import get_settings
from .errors import ConnectBlocked

log = logging.getLogger(__name__)

_ephemeral_key: bytes | None = None


def _fernet() -> Fernet:
    global _ephemeral_key
    settings = get_settings()
    key = settings.connect_token_key
    if not key:
        if _ephemeral_key is None:
            _ephemeral_key = Fernet.generate_key()
            log.warning("CONNECT_TOKEN_KEY is not set; using an ephemeral local dev key.")
        key = _ephemeral_key
    if isinstance(key, str):
        key = key.encode()
    try:
        return Fernet(key)
    except Exception as exc:
        raise RuntimeError("CONNECT_TOKEN_KEY is not a valid Fernet key") from exc


def make_token(
    uri: str,
    sid: str,
    ttl: int = 1800,
    now: float | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    payload: dict[str, Any] = {
        "uri": uri,
        "sid": sid,
        "exp": time.time() + ttl if now is None else now + ttl,
    }
    if extra:
        payload.update(extra)
    data = json.dumps(payload).encode("utf-8")
    if now is None:
        token = _fernet().encrypt(data)
    else:
        token = _fernet().encrypt_at_time(data, int(now))
    return token.decode("utf-8")


def read_token(token: str, ttl: int = 1800) -> dict[str, Any]:
    if not token or len(token) > 10000:
        raise ConnectBlocked("session_expired")
    try:
        data = json.loads(_fernet().decrypt(token.encode("utf-8"), ttl=ttl))
    except (InvalidToken, ValueError, TypeError):
        raise ConnectBlocked("session_expired")
    except Exception:
        raise ConnectBlocked("session_expired")
    if not data.get("uri") or not data.get("sid"):
        raise ConnectBlocked("session_expired")
    if data.get("exp") and float(data["exp"]) < time.time():
        raise ConnectBlocked("session_expired")
    return data
