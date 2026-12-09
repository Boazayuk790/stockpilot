from functools import lru_cache
from typing import Any

import redis
import structlog
from fastapi import HTTPException, Request

from app.core.config import get_settings

log = structlog.get_logger()


@lru_cache
def _client() -> Any:
    return redis.Redis.from_url(get_settings().redis_url, socket_timeout=1)


class RateLimiter:
    """Fixed-window counter per client IP. Fails open if Redis is unavailable.

    Behind a reverse proxy, request.client.host is the proxy's address. Trusted-proxy
    handling is a deployment-phase task.
    """

    def __init__(
        self, name: str, limit: int, window_seconds: int, *, enabled: bool | None = None
    ) -> None:
        self.name = name
        self.limit = limit
        self.window = window_seconds
        self.enabled = enabled

    def __call__(self, request: Request) -> None:
        enabled = get_settings().rate_limit_enabled if self.enabled is None else self.enabled
        if not enabled:
            return
        ip = request.client.host if request.client else "unknown"
        key = f"rl:{self.name}:{ip}"
        try:
            pipe = _client().pipeline()
            pipe.incr(key)
            pipe.expire(key, self.window, nx=True)  # TTL set once, on the first hit
            count = int(pipe.execute()[0])
        except redis.RedisError:
            log.exception("rate_limiter_unavailable")
            return
        if count > self.limit:
            raise HTTPException(
                status_code=429,
                detail="too many requests",
                headers={"Retry-After": str(self.window)},
            )
