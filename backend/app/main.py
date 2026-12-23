import re
import time
import uuid
from collections.abc import Awaitable, Callable

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    alerts,
    auth,
    catalog,
    forecast,
    health,
    purchase_orders,
    reorder,
    sales_orders,
    stock,
    tenants,
)
from app.core.config import get_settings
from app.core.logging import configure_logging

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
log = structlog.get_logger()


async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(
        request_id=request_id, method=request.method, path=request.url.path
    )
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["x-request-id"] = request_id
    log.info(
        "request_completed",
        status_code=response.status_code,
        duration_ms=round((time.perf_counter() - start) * 1000, 1),
    )
    return response


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.environment != "local")
    app = FastAPI(title="StockPilot API", version="0.1.0")
    app.middleware("http")(request_context)
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key"],
        expose_headers=["X-Request-ID", "Idempotency-Key"],
    )
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(tenants.router)
    app.include_router(catalog.router)
    app.include_router(stock.router)
    app.include_router(sales_orders.router)
    app.include_router(purchase_orders.router)
    app.include_router(alerts.router)
    app.include_router(forecast.router)
    app.include_router(reorder.router)
    return app


app = create_app()
