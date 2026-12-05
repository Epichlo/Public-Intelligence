"""The node relays its own contribution figures to the host's dashboard (D15).

The dashboard talks to the node's control API with the node's control token. The
node asks the Scheduler with its own credential. No operator secret is involved.
"""

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from node.clients import SchedulerClient, SchedulerError
from node.core.configuration import Settings
from node.main import app

FIGURES = {
    "node_id": "node-1",
    "credits_contributed": 0.25,
    "credits_are_redeemable": False,
    "totals_window": "recent",
    "totals_window_size": 500,
    "totals": {"requests": 2, "prompt_tokens": 9, "completion_tokens": 30, "failed_requests": 0},
    "recent": [{"request_id": "chatcmpl-1", "model": "llama3", "completion_tokens": 30}],
}


def _settings() -> Settings:
    return Settings(
        node_id="node-1",
        scheduler_url="https://scheduler.test",
        network_auth_token="this-nodes-own-credential",
        fleet_token="the-fleet-token",
    )


async def test_the_client_asks_for_its_own_record_with_both_credentials() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=FIGURES)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = SchedulerClient(_settings(), client=http)

        figures = await client.contribution("node-1")

    assert figures == FIGURES
    assert seen[0].method == "GET"
    assert seen[0].url == "https://scheduler.test/nodes/node-1/contribution"
    assert seen[0].headers["X-Network-Auth-Token"] == "the-fleet-token"
    assert seen[0].headers["X-Node-Credential"] == "this-nodes-own-credential"
    assert "X-Operator-Token" not in seen[0].headers


async def test_a_refusal_carries_its_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": "no"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = SchedulerClient(_settings(), client=http)

        with pytest.raises(SchedulerError) as raised:
            await client.contribution("node-1")

    assert raised.value.status_code == 403


async def test_a_reply_that_is_not_an_object_is_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=["not", "an", "object"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = SchedulerClient(_settings(), client=http)

        with pytest.raises(SchedulerError):
            await client.contribution("node-1")


class _StubClient:
    def __init__(self, result: dict[str, Any] | SchedulerError) -> None:
        self.result = result
        self.asked_for: list[str] = []

    async def contribution(self, node_id: str) -> dict[str, Any]:
        self.asked_for.append(node_id)
        if isinstance(self.result, SchedulerError):
            raise self.result
        return self.result


@pytest.fixture
def http() -> Iterator[TestClient]:
    saved = {k: getattr(app.state, k, None) for k in ("scheduler_client", "runtime")}
    yield TestClient(app)
    for key, value in saved.items():
        setattr(app.state, key, value)


def _install(stub: _StubClient) -> None:
    app.state.scheduler_client = stub
    app.state.runtime = type("R", (), {"settings": _settings()})()


def test_the_route_relays_the_schedulers_figures_for_this_node(http: TestClient) -> None:
    stub = _StubClient(FIGURES)
    _install(stub)

    response = http.get("/api/v1/node/contribution")

    assert response.status_code == 200
    assert response.json() == FIGURES
    assert stub.asked_for == ["node-1"]


def test_an_unreachable_scheduler_is_a_502_that_says_so(http: TestClient) -> None:
    _install(_StubClient(SchedulerError("connection refused")))

    response = http.get("/api/v1/node/contribution")

    assert response.status_code == 502
    assert "could not be reached" in response.json()["detail"]


def test_a_scheduler_refusal_is_a_502_naming_the_status_not_a_node_401(
    http: TestClient,
) -> None:
    """A relayed 401/403 would read as the node refusing the dashboard's own token."""
    _install(_StubClient(SchedulerError("refused: secret-looking upstream text", status_code=403)))

    response = http.get("/api/v1/node/contribution")

    assert response.status_code == 502
    assert "403" in response.json()["detail"]
    assert "secret-looking upstream text" not in response.text
