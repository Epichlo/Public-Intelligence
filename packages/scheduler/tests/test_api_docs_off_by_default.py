"""FastAPI's docs and schema routes are off unless the operator turns them on.

`/openapi.json`, `/docs`, `/docs/oauth2-redirect` and `/redoc` are FastAPI defaults.
They answered anyone with no credential, and nobody had decided they should: the
route ratchet listed them as UNDECIDED (M-cd377f2724). Decided 2026-11-22: off by
default, `SCHEDULER_API_DOCS=true` turns them on for local development, and a
Scheduler running with them on says so at startup, the way open registration does.
See specs/scheduler-api-docs-off-by-default.md.
"""

from __future__ import annotations

import inspect

import pytest
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from scheduler import main
from scheduler.core.config import Settings
from scheduler.main import create_app, warn_if_api_docs_enabled

DOCS_ROUTES = ["/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"]


@pytest.mark.parametrize("path", DOCS_ROUTES)
def test_the_docs_routes_are_not_served_by_default(path: str) -> None:
    assert TestClient(create_app()).get(path).status_code == 404


def test_the_flag_turns_them_on() -> None:
    client = TestClient(create_app(api_docs=True))

    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    assert "/v1/chat/completions" in schema.json()["paths"]
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200


def test_the_setting_is_off_unless_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SCHEDULER_API_DOCS", raising=False)
    assert Settings().api_docs is False

    monkeypatch.setenv("SCHEDULER_API_DOCS", "true")
    assert Settings().api_docs is True


def test_the_deployed_app_takes_the_setting() -> None:
    """`create_app` never reads settings (see its docstring); the module bottom does."""
    source = inspect.getsource(main)
    deployed = source[source.rindex("app = create_app(") :]
    assert "api_docs=get_settings().api_docs" in deployed


def test_docs_on_says_so_at_startup() -> None:
    with capture_logs() as logs:
        warn_if_api_docs_enabled(create_app(api_docs=True))

    warnings = [e for e in logs if e["event"] == "api_docs_enabled"]
    assert len(warnings) == 1
    assert warnings[0]["log_level"] == "warning"
    assert "without a credential" in warnings[0]["detail"]


def test_docs_off_stays_quiet() -> None:
    with capture_logs() as logs:
        warn_if_api_docs_enabled(create_app())

    assert not [e for e in logs if e["event"] == "api_docs_enabled"]


def test_startup_runs_the_warning() -> None:
    assert "warn_if_api_docs_enabled(app)" in inspect.getsource(main.lifespan)
