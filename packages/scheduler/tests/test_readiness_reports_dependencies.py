"""`/health` is liveness; `/health/ready` is readiness and must see its dependencies.

`ZenohRouter.start` logs a failed `zenoh.open` and carries on with no session, so a
Scheduler whose mesh listener never came up still answered both probes 200, and the
compose healthcheck that gates the nodes passed (M-0d89839013, M-b855b27c8b,
M-9187abab14). Readiness now reports not-ready (503) when the mesh router has no
session or the SQLite store cannot answer a read. `/health` stays 200: restarting a
process is not how a store or a port conflict gets fixed, and liveness says only
that the process is up.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
import zenoh
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scheduler.core.config import Settings
from scheduler.main import create_app
from scheduler.persistence.sqlite_store import SQLiteStore


def _live_router() -> SimpleNamespace:
    return SimpleNamespace(session=object())


def test_a_failed_zenoh_open_is_not_ready_but_still_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real lifespan, with `zenoh.open` failing the way a taken port does."""

    def refuse(_config: object) -> object:
        raise zenoh.ZError("Address already in use")

    monkeypatch.setattr("scheduler.core.zenoh_router.zenoh.open", refuse)
    lifespan_settings = Settings(network_auth_token="t", canary_check_interval_seconds=3600.0)
    monkeypatch.setattr("scheduler.main.get_settings", lambda: lifespan_settings)

    with TestClient(create_app()) as client:
        assert cast(FastAPI, client.app).state.zenoh_router.session is None
        assert client.get("/health").status_code == 200
        ready = client.get("/health/ready")

    assert ready.status_code == 503
    body = ready.json()
    assert body["status"] == "not_ready"
    assert body["mesh"] == "down"


def test_no_router_at_all_is_not_ready() -> None:
    """A lifespan that never ran is not a ready Scheduler: fail closed."""
    client = TestClient(create_app())
    assert client.get("/health/ready").status_code == 503


def test_ready_with_a_live_mesh_and_no_store() -> None:
    """Persistence off (SCHEDULER_DATABASE_PATH="") is the operator's choice, not an outage."""
    app = create_app()
    app.state.zenoh_router = _live_router()
    response = TestClient(app).get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["mesh"] == "up"
    assert body["store"] == "disabled"


def test_an_unusable_sqlite_store_is_not_ready(tmp_path: Path) -> None:
    """A real SQLite file: ready while it answers a read, not ready once it cannot."""
    store = SQLiteStore(tmp_path / "scheduler.db")
    app = create_app(store=store)
    app.state.zenoh_router = _live_router()
    client = TestClient(app)

    first = client.get("/health/ready")
    assert first.status_code == 200
    assert first.json()["store"] == "ok"

    store._conn.execute("DROP TABLE usage_records")
    broken = client.get("/health/ready")
    assert broken.status_code == 503
    assert broken.json()["store"] == "error"
    assert broken.json()["mesh"] == "up"
    # Liveness does not depend on it.
    assert client.get("/health").status_code == 200
