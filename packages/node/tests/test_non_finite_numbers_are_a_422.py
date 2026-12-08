"""A non-finite number anywhere in a request is a 422, never a 500.

Python's JSON parser accepts `NaN`, `Infinity` and `-Infinity`, and reads `1e999` as
infinity. FastAPI's default 422 body echoes the offending value back as
`detail[].input`, and the response encoder (`allow_nan=False`) cannot write a
non-finite one, so a bad request became a 500. The handler no longer echoes client
input. The Scheduler's half is its own test of the same name.

Auth is overridden: what is under test is validation and the error body.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from node.api.auth import verify_node_auth
from node.api.inference import get_ollama_client
from node.main import create_app
from node.models import InferenceResponse

NON_FINITE = ["NaN", "Infinity", "-Infinity", "1e999", "-1e999"]
_MARK = "__non_finite_here__"

BODY_ROUTES: list[tuple[str, dict[str, Any]]] = [
    (
        "/infer",
        {
            "model": "m",
            "prompt": "p",
            "stream": False,
            "max_tokens": 5,
            "temperature": 0.5,
            "cache_scope": "s",
            "worktree_target_branch": "main",
        },
    ),
    ("/api/v1/node/control", {"action": "stop"}),
]


class _Ollama:
    async def generate(self, request: Any) -> InferenceResponse:
        return InferenceResponse(model=request.model, response="ok")


def _paths(value: Any, path: tuple[str | int, ...] = ()) -> Iterator[tuple[str | int, ...]]:
    yield path
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _paths(child, (*path, key))


def _with_raw(template: dict[str, Any], path: tuple[str | int, ...], token: str) -> str:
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
    app = create_app()
    app.dependency_overrides[verify_node_auth] = lambda: None
    app.dependency_overrides[get_ollama_client] = lambda: _Ollama()
    app.state.runtime = SimpleNamespace(is_running=False)
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("token", NON_FINITE)
@pytest.mark.parametrize(("url", "template"), BODY_ROUTES, ids=[r[0] for r in BODY_ROUTES])
def test_a_non_finite_value_at_any_position_is_a_422(
    client: TestClient, url: str, template: dict[str, Any], token: str
) -> None:
    assert client.post(url, json=template).status_code == 200
    wrong: list[str] = []
    for path in _paths(template):
        body = _with_raw(template, path, token)
        response = client.post(url, content=body, headers={"Content-Type": "application/json"})
        if response.status_code != 422 or "Traceback" in response.text:
            wrong.append(f"{path}: {response.status_code} {response.text[:80]!r}")
    assert wrong == [], f"{url} with {token}"


@pytest.mark.parametrize(
    "url", ["/api/v1/sandbox/logs?limit={}", "/api/v1/sandbox/logs/stream?max_events={}"]
)
@pytest.mark.parametrize("token", NON_FINITE)
def test_a_non_finite_query_number_is_a_422(client: TestClient, url: str, token: str) -> None:
    response = client.get(url.format(token))

    assert response.status_code == 422
    assert "Traceback" not in response.text


def test_a_refusal_does_not_echo_what_the_client_sent(client: TestClient) -> None:
    canary = "canary-value-that-must-not-come-back"

    response = client.post("/infer", json={"model": "m", "prompt": "p", "max_tokens": canary})

    assert response.status_code == 422
    assert canary not in response.text
    for entry in response.json()["detail"]:
        assert set(entry) == {"type", "loc", "msg"}
