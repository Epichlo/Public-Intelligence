"""A non-finite number anywhere in a request is a 422, never a 500.

Python's JSON parser accepts `NaN`, `Infinity` and `-Infinity`, and reads `1e999` as
infinity. When such a value failed validation, the 422 body echoed it back in
`detail[].input`, and the response encoder (`allow_nan=False`) could not write it:
the client got a 500. That held for any field, numeric or not, because the echo is of
whatever the client sent there. The handlers no longer echo client input at all.

Auth dependencies are overridden: what is under test is validation and the error
body, which every route shares, not who may call it.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from scheduler.api.auth import verify_auth_token, verify_operator_read
from scheduler.api.credentials import verify_operator
from scheduler.api.ingress import verify_jwt
from scheduler.core.config import Settings, get_settings
from scheduler.core.rate_limiter import TokenBucketLimiter
from scheduler.main import create_app
from tests.responses import HTTPResponse

NON_FINITE = ["NaN", "Infinity", "-Infinity", "1e999", "-1e999"]
_MARK = "__non_finite_here__"

_NODE = {
    "node_id": "n1",
    "hostname": "n1.local",
    "ip_address": "127.0.0.1",
    "region": "local",
    "gpu": {"name": "g", "vram_total_gb": 24.0, "vram_available_gb": 24.0},
    "cpu_cores": 8,
    "ram_total_gb": 32.0,
    "available_models": ["llama3"],
}
_HEARTBEAT = {
    "node_id": "n1",
    "timestamp": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
    "status": "online",
    "queue_length": 0,
    "cpu_utilization": 10.0,
    "ram_available_gb": 16.0,
    "gpu_utilization": 5.0,
    "vram_available_gb": 20.0,
}

# Every body route, with a template naming every field its model declares.
BODY_ROUTES: list[tuple[str, str, dict[str, Any]]] = [
    (
        "POST",
        "/v1/chat/completions",
        {
            "model": "m",
            "messages": [{"role": "user", "content": "hi"}],
            "stream": False,
            "temperature": 0.5,
            "max_tokens": 5,
            "split_inference": False,
        },
    ),
    (
        "POST",
        "/v1/batch",
        {
            "requests": [{"custom_id": "a", "model": "m", "prompt": "p", "max_tokens": 5}],
            "priority": "batch",
        },
    ),
    (
        "POST",
        "/v1/credentials",
        {"tenant_id": "t", "subject": "s", "ttl_hours": 1, "kid": "primary"},
    ),
    ("POST", "/api/v1/tasks/submit", {"task_id": "t", "action": "a", "data": {"x": 1}}),
    ("POST", "/schedule", {"model_name": "m"}),
    ("POST", "/heartbeat", _HEARTBEAT),
    ("POST", "/nodes/register", _NODE),
    ("PUT", "/nodes/n1/models", {"available_models": ["llama3"]}),
]

# Free-form by declaration (`TaskSubmission.data: dict[str, Any]`): any JSON value is
# valid there, so a non-finite one is not a validation error. The route must answer as
# it does without it, which for task submission is its honest 501.
FREE_FORM = {("/api/v1/tasks/submit", ("data", "x"))}


def _paths(value: Any, path: tuple[str | int, ...] = ()) -> Iterator[tuple[str | int, ...]]:
    yield path
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _paths(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _paths(child, (*path, index))


def _with_raw(template: dict[str, Any], path: tuple[str | int, ...], token: str) -> str:
    """`template` as JSON text with the raw token `token` at `path`."""
    if not path:
        return token
    body: Any = json.loads(json.dumps(template))
    cursor = body
    for part in path[:-1]:
        cursor = cursor[part]
    cursor[path[-1]] = _MARK
    return json.dumps(body).replace(json.dumps(_MARK), token)


@pytest.fixture
def client() -> TestClient:
    app = create_app(rate_limiter=TokenBucketLimiter(capacity=10_000, refill_rate=10_000.0))
    app.dependency_overrides[get_settings] = lambda: Settings(network_auth_token="fleet")
    app.dependency_overrides[verify_jwt] = lambda: {"sub": "s", "tenant_id": "t"}
    app.dependency_overrides[verify_auth_token] = lambda: None
    app.dependency_overrides[verify_operator] = lambda: None
    app.dependency_overrides[verify_operator_read] = lambda: None
    return TestClient(app, raise_server_exceptions=False)


def _send(client: TestClient, method: str, url: str, body: str) -> HTTPResponse:
    response: HTTPResponse = client.request(
        method, url, content=body, headers={"Content-Type": "application/json"}
    )
    return response


@pytest.mark.parametrize("token", NON_FINITE)
@pytest.mark.parametrize(
    ("method", "url", "template"), BODY_ROUTES, ids=[r[1] for r in BODY_ROUTES]
)
def test_a_non_finite_value_at_any_position_is_a_clean_4xx(
    client: TestClient, method: str, url: str, template: dict[str, Any], token: str
) -> None:
    baseline = _send(client, method, url, json.dumps(template)).status_code
    wrong: list[str] = []
    for path in _paths(template):
        response = _send(client, method, url, _with_raw(template, path, token))
        expected = baseline if (url, path) in FREE_FORM else 422
        if response.status_code != expected or "Traceback" in response.text:
            wrong.append(f"{path}: {response.status_code} {response.text[:80]!r}")
    assert wrong == [], f"{url} with {token}"


@pytest.mark.parametrize("token", NON_FINITE)
def test_a_non_finite_query_number_is_a_422(client: TestClient, token: str) -> None:
    response = client.get(f"/usage?limit={token}")

    assert response.status_code == 422
    assert "Traceback" not in response.text


@pytest.mark.parametrize("url", ["/v1/chat/completions", "/nodes/register"])
def test_a_refusal_does_not_echo_what_the_client_sent(client: TestClient, url: str) -> None:
    """A wrongly typed value is named by location and reason, never repeated back."""
    canary = "canary-value-that-must-not-come-back"
    if url == "/nodes/register":
        body: dict[str, Any] = {**_NODE, "cpu_cores": canary}
    else:
        body = {"model": "m", "messages": [{"role": "user", "content": "hi"}], "max_tokens": canary}

    response = client.post(url, json=body)

    assert response.status_code == 422
    assert canary not in response.text
    for entry in response.json()["detail"]:
        assert set(entry) == {"type", "loc", "msg"}
