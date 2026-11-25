"""The node's control routes read the injected Settings, not the global `get_settings()`.

With no runtime on `app.state`, `GET /api/v1/node/telemetry` took its node id and
`POST /api/v1/node/control` built its Runtime from a `get_settings()` call inside the
route, so a dependency override reached the auth check and not the answer. Each test
overrides Settings by dependency only, with a value the global does not have.
"""

from typing import Any
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from node.core.configuration import Settings, get_settings
from node.main import app

NODE_ID = "injected-node-7"


def _client_without_runtime() -> tuple[TestClient, Settings]:
    assert get_settings().node_id != NODE_ID
    injected = Settings(node_id=NODE_ID)
    app.dependency_overrides[get_settings] = lambda: injected
    app.state._state.pop("runtime", None)
    return TestClient(app), injected


def test_telemetry_without_a_runtime_reports_the_injected_node_id() -> None:
    client, _ = _client_without_runtime()
    metrics: dict[str, Any] = {}
    with patch("node.api.control.TelemetryCollector.collect", new=AsyncMock(return_value=metrics)):
        response = client.get("/api/v1/node/telemetry")
    assert response.status_code == 200, response.text
    assert response.json()["node_id"] == NODE_ID


def test_control_builds_its_runtime_from_the_injected_settings() -> None:
    client, injected = _client_without_runtime()
    response = client.post("/api/v1/node/control", json={"action": "stop"})
    assert response.status_code == 200, response.text
    assert response.json()["runtime_running"] is False
    assert app.state.runtime.settings is injected
