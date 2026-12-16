from __future__ import annotations

import time
from dataclasses import dataclass

from .cache import counter_incr


@dataclass
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int


def check_rate_limit(scope: str, identifier: str, limit: int, window_seconds: int) -> RateLimitResult:
    now = int(time.time())
    bucket = now // window_seconds
    key = f"t2s:rl:{scope}:{identifier}:{bucket}"
    count = counter_incr(key, window_seconds + 5)
    retry_after = max(1, window_seconds - (now % window_seconds))
    return RateLimitResult(
        allowed=count <= limit,
        limit=limit,
        remaining=max(0, limit - count),
        retry_after=retry_after,
    )
