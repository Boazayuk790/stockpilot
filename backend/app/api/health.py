from typing import Annotated

import redis
import structlog
from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db

router = APIRouter(prefix="/health", tags=["health"])
log = structlog.get_logger()


@router.get("/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready(response: Response, db: Annotated[Session, Depends(get_db)]) -> dict[str, object]:
    checks: dict[str, str] = {}

    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        log.exception("readiness_database_failed")
        checks["database"] = "fail"

    try:
        client = redis.Redis.from_url(get_settings().redis_url, socket_timeout=1)
        client.ping()
        checks["redis"] = "ok"
    except Exception:
        log.exception("readiness_redis_failed")
        checks["redis"] = "fail"

    healthy = all(v == "ok" for v in checks.values())
    if not healthy:
        response.status_code = 503
    return {"status": "ready" if healthy else "degraded", "checks": checks}
