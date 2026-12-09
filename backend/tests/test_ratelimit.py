import uuid

import redis
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core import ratelimit
from app.core.ratelimit import RateLimiter


def _app(limiter: RateLimiter) -> TestClient:
    app = FastAPI()

    @app.get("/x", dependencies=[Depends(limiter)])
    def x() -> dict[str, str]:
        return {"ok": "yes"}

    return TestClient(app)


def test_requests_over_the_limit_get_429():
    client = _app(RateLimiter(f"t-{uuid.uuid4()}", limit=3, window_seconds=60, enabled=True))
    codes = [client.get("/x").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    assert client.get("/x").headers["retry-after"] == "60"


def test_limiter_fails_open_when_redis_is_down(monkeypatch):
    def broken():
        raise redis.ConnectionError("down")

    monkeypatch.setattr(ratelimit, "_client", broken)
    client = _app(RateLimiter("t-open", limit=1, window_seconds=60, enabled=True))
    assert [client.get("/x").status_code for _ in range(3)] == [200, 200, 200]
