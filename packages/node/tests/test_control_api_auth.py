"""Regression tests proving the Node's control and inference routes require auth.

Until 2026-08-02 every route on the Node was unauthenticated while the server
bound 0.0.0.0 by default. Anyone able to reach the port could stop the node
(`POST /api/v1/node/control`), read its sandbox logs, or spend its GPU
(`POST /infer`).

These tests fail if any protected route stops requiring `X-Network-Auth-Token`,
and they pin the fail-closed behaviour: a node with no token configured must
reject rather than serve.
"""

from collections.abc import Iterator, Mapping
from typing import Any, Protocol

import pytest
from fastapi.testclient import TestClient

from node.clients.scheduler import SchedulerError
from node.core.configuration import Settings, get_settings
from node.main import app

# Opt out of conftest's auth bypass -- this module must exercise the real thing.
pytestmark = pytest.mark.real_auth

TOKEN = "test-node-secret-token"

# (method, path, json body). Every one of these must require the credential.
PROTECTED_ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/api/v1/node/telemetry", None),
    ("GET", "/api/v1/node/contribution", None),
    ("POST", "/api/v1/node/control", {"action": "stop"}),
    ("GET", "/api/v1/sandbox/logs", None),
    ("GET", "/api/v1/sandbox/logs/stream?max_events=1", None),
    ("POST", "/infer", {"model": "llama3", "prompt": "hi"}),
    ("GET", "/models", None),
]

# Deliberately open: container HEALTHCHECK and liveness probes call these
# without credentials. Pinned so they are not locked down by accident.
OPEN_ROUTES: list[str] = ["/health", "/health/ready"]


def _client() -> TestClient:
    """A client that RAISES a server-side exception rather than reporting a 500.

    This used to pass `raise_server_exceptions=False`, because other modules left
    mocks on `app.state`; an exception inside the auth dependency then read as a
    500, which the positive control counted as "accepted" (M-e77e1240be). conftest's
    `restore_app_state` now removes the leak at its source, so every request below
    lands on a clean app and each answer is exact.
    """
    return TestClient(app)


# What each protected route answers once a valid credential is through, on a node
# with no runtime and no Ollama client: four handlers serve, and the two that need
# Ollama report it as missing -- which is the handler's own dependency speaking, so
# the request was past auth. Exact, so a removed route (404) or a crash cannot pass
# as accepted (M-d81e238790).
_NO_OLLAMA = "OllamaClient is not initialized in application state."
ACCEPTED: dict[str, tuple[int, str | None]] = {
    "/api/v1/node/telemetry": (200, None),
    "/api/v1/node/control": (200, None),
    "/api/v1/sandbox/logs": (200, None),
    "/api/v1/sandbox/logs/stream?max_events=1": (200, None),
    "/infer": (500, _NO_OLLAMA),
    "/models": (500, _NO_OLLAMA),
    # Relays to the Scheduler (D15); with the stub below it is unreachable, which is
    # the handler's own 502, past auth.
    "/api/v1/node/contribution": (
        502,
        "The Scheduler could not be reached, so this node's figures are unknown.",
    ),
}


class _UnreachableScheduler:
    """Stands in for the node's Scheduler client: the contribution relay must not
    dial whatever the default scheduler_url happens to be on the machine."""

    async def contribution(self, node_id: str) -> dict[str, Any]:
        raise SchedulerError("unreachable")


def _settings(token: str | None) -> Settings:
    """Build a Settings instance carrying the given auth token."""
    return Settings(network_auth_token=token)


@pytest.fixture
def configured() -> Iterator[TestClient]:
    """Client for a node that has an auth token configured."""
    app.dependency_overrides[get_settings] = lambda: _settings(TOKEN)
    try:
        yield _client()
    finally:
        app.dependency_overrides.pop(get_settings, None)


@pytest.fixture
def unconfigured() -> Iterator[TestClient]:
    """Client for a node with no auth token configured at all."""
    app.dependency_overrides[get_settings] = lambda: _settings(None)
    try:
        yield _client()
    finally:
        app.dependency_overrides.pop(get_settings, None)


class _Response(Protocol):
    """What this file reads from a response, as httpx and httpx2 both define it.

    TestClient returns httpx's Response, or httpx2's in newer FastAPI releases, and the
    two are unrelated classes. `Any` type-checked under both, and also let a misspelt
    attribute through. (The scheduler suite has the same Protocol in tests/responses.py;
    the two test packages cannot import each other.)
    """

    @property
    def status_code(self) -> int: ...

    @property
    def text(self) -> str: ...

    @property
    def headers(self) -> Mapping[str, str]: ...

    def json(self, **kwargs: Any) -> Any: ...


def _call(
    client: TestClient, method: str, path: str, body: Any, headers: dict[str, str]
) -> _Response:
    """Issue a request against a route regardless of verb."""
    if method == "POST":
        return client.post(path, json=body, headers=headers)
    return client.get(path, headers=headers)


@pytest.mark.parametrize(("method", "path", "body"), PROTECTED_ROUTES)
def test_missing_credential_is_rejected(
    configured: TestClient, method: str, path: str, body: Any
) -> None:
    """A request with no X-Network-Auth-Token must never reach the handler."""
    response = _call(configured, method, path, body, {})
    assert response.status_code in (401, 403), (
        f"UNAUTHENTICATED ACCESS: {method} {path} returned {response.status_code}"
    )


@pytest.mark.parametrize(("method", "path", "body"), PROTECTED_ROUTES)
def test_wrong_credential_is_rejected(
    configured: TestClient, method: str, path: str, body: Any
) -> None:
    """A request bearing the wrong token must be rejected."""
    response = _call(configured, method, path, body, {"X-Network-Auth-Token": "wrong"})
    assert response.status_code in (401, 403), (
        f"BAD CREDENTIAL ACCEPTED: {method} {path} returned {response.status_code}"
    )


@pytest.mark.parametrize(("method", "path", "body"), PROTECTED_ROUTES)
def test_unconfigured_node_fails_closed(
    unconfigured: TestClient, method: str, path: str, body: Any
) -> None:
    """A node with no token configured must reject, not serve openly.

    This is the deliberate difference from Scheduler's verify_auth_token, which
    returns successfully when no token is set. On a 0.0.0.0-bound control API
    that behaviour is the vulnerability itself.
    """
    response = _call(unconfigured, method, path, body, {"X-Network-Auth-Token": "anything"})
    assert response.status_code in (401, 403), (
        f"FAILED OPEN: {method} {path} served a request with no token configured "
        f"(status {response.status_code})"
    )


@pytest.mark.parametrize("configured_token", [None, ""])
@pytest.mark.parametrize(
    "headers",
    [{}, {"X-Network-Auth-Token": ""}, {"X-Network-Auth-Token": "anything"}],
    ids=["no-header", "empty-header", "some-header"],
)
@pytest.mark.parametrize(("method", "path", "body"), PROTECTED_ROUTES)
def test_an_unset_or_blank_node_token_refuses_every_header(
    configured_token: str | None, headers: dict[str, str], method: str, path: str, body: Any
) -> None:
    """The test above sends a header to a node configured with None. A blank token
    and a missing or empty header are the cases a check written as `is None` or as
    "compare whatever is there" lets through: "" matches "" (M-bd3fc4f5f1,
    M-8d71fd7b30).
    """
    app.dependency_overrides[get_settings] = lambda: _settings(configured_token)
    try:
        response = _call(_client(), method, path, body, headers)
    finally:
        app.dependency_overrides.pop(get_settings, None)
    assert response.status_code in (401, 403), (
        f"FAILED OPEN: {method} {path} with token {configured_token!r} and headers "
        f"{headers} returned {response.status_code}"
    )


@pytest.mark.parametrize(("method", "path", "body"), PROTECTED_ROUTES)
def test_valid_credential_is_accepted(
    configured: TestClient, method: str, path: str, body: Any
) -> None:
    """Positive control: the correct token must still get through.

    Guards against 'fixing' this by rejecting everything. The handler may still
    fail downstream (no Ollama, no runtime), so this asserts only that the
    request was not turned away at the authentication layer.
    """
    app.state.scheduler_client = _UnreachableScheduler()  # conftest restores app.state
    response = _call(configured, method, path, body, {"X-Network-Auth-Token": TOKEN})
    status, detail = ACCEPTED[path]
    assert response.status_code == status, (
        f"{method} {path} with a valid credential: {response.status_code} {response.text[:200]}"
    )
    if detail is not None:
        assert response.json()["detail"] == detail, response.text[:200]


@pytest.mark.parametrize("path", OPEN_ROUTES)
def test_health_routes_stay_open(configured: TestClient, path: str) -> None:
    """Health probes must keep working without a credential."""
    response = configured.get(path)
    # The handler answered, without a credential: with no Ollama client on a clean
    # app that is its own 500, not a pass for any status but 401/403 (M-e77e1240be).
    assert response.status_code == 500, (
        f"{path} answered {response.status_code} without a credential; container "
        f"healthchecks and liveness probes call it without one: {response.text[:200]}"
    )
    assert response.json()["detail"] == _NO_OLLAMA, response.text[:200]
