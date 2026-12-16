from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import httpx

from .config import get_settings

log = logging.getLogger(__name__)

_lock = threading.RLock()
_memory: dict[str, tuple[Any, float]] = {}


def _upstash(commands: list[list[Any]]) -> Any:
    s = get_settings()
    if not s.upstash_redis_rest_url or not s.upstash_redis_rest_token:
        return None
    try:
        response = httpx.post(
            f"{s.upstash_redis_rest_url.rstrip('/')}/pipeline",
            json=commands,
            headers={"Authorization": f"Bearer {s.upstash_redis_rest_token}"},
            timeout=3,
        )
        if response.status_code >= 400:
            log.warning("Upstash error status=%s", response.status_code)
            return None
        return response.json()
    except Exception as exc:  # pragma: no cover - network failure
        log.warning("Upstash unavailable: %s", exc)
        return None


def _mem_get(key: str) -> Any:
    with _lock:
        item = _memory.get(key)
        if not item:
            return None
        value, expires = item
        if expires < time.time():
            _memory.pop(key, None)
            return None
        return value


def _mem_set(key: str, value: Any, ttl: int) -> None:
    with _lock:
        now = time.time()
        if len(_memory) > 5000:
            expired = [k for k, (_, e) in _memory.items() if e < now]
            for k in expired:
                _memory.pop(k, None)
            if len(_memory) > 5000:
                _memory.clear()
        _memory[key] = (value, now + ttl)


def cache_get_json(key: str) -> Any:
    result = _upstash([["GET", key]])
    if isinstance(result, list) and result:
        raw = result[0].get("result")
        if raw:
            try:
                return json.loads(raw)
            except (TypeError, ValueError):
                return None
    return _mem_get(key)


def cache_set_json(key: str, value: Any, ttl: int = 3600) -> None:
    payload = json.dumps(value, separators=(",", ":"))
    result = _upstash([["SET", key, payload, "EX", ttl]])
    if result is None:
        _mem_set(key, value, ttl)


def counter_incr(key: str, ttl: int) -> int:
    result = _upstash([["INCR", key], ["EXPIRE", key, ttl]])
    if isinstance(result, list) and result:
        try:
            return int(result[0].get("result") or 0)
        except (TypeError, ValueError):
            return 0
    with _lock:
        current = _mem_get(key) or 0
        current = int(current) + 1
        _mem_set(key, current, ttl)
        return current


def clear_memory_cache() -> None:
    with _lock:
        _memory.clear()
