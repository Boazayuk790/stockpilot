from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.main import app

client = TestClient(app)


class BrokenSession:
    def execute(self, *args: object, **kwargs: object) -> None:
        raise RuntimeError("db down")


@pytest.fixture
def broken_db() -> Iterator[None]:
    app.dependency_overrides[get_db] = lambda: BrokenSession()
    yield
    app.dependency_overrides.clear()


def test_live_returns_ok() -> None:
    r = client.get("/health/live")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_request_id_is_generated_when_absent() -> None:
    assert len(client.get("/health/live").headers["x-request-id"]) == 32


def test_valid_request_id_is_echoed() -> None:
    r = client.get("/health/live", headers={"x-request-id": "abc-12345678"})
    assert r.headers["x-request-id"] == "abc-12345678"


def test_malicious_request_id_is_replaced() -> None:
    r = client.get("/health/live", headers={"x-request-id": "bad id"})
    assert r.headers["x-request-id"] != "bad id"
    assert len(r.headers["x-request-id"]) == 32


@pytest.mark.integration
def test_ready_ok_with_real_dependencies() -> None:
    r = client.get("/health/ready")
    assert r.status_code == 200
    assert r.json()["checks"] == {"database": "ok", "redis": "ok"}


def test_ready_returns_503_when_database_down(broken_db: None) -> None:
    r = client.get("/health/ready")
    assert r.status_code == 503
    assert r.json()["checks"]["database"] == "fail"
