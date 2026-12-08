"""`max_tokens` leaves the Scheduler on every dispatch path (independent verifier).

The gateway validated `max_tokens` and then dropped it: neither transport carried it,
so the dashboard's 1024-token cap on the operator's playground identity (D17) bounded
nothing. These pin what each path sends to the node. The node's half, and the root
end-to-end through a real Ollama stand-in, are in the node suite and
`tests/test_openai_sdk.py`.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from pi_shared.mesh_protocol import MeshInferenceRequest

from scheduler.core import node_dispatch
from scheduler.core.config import Settings
from scheduler.core.mesh_protocol import encode_done, encode_result, verify_request
from tests.test_mesh_inference_client import NODE_ID, TOKEN, FakeReply, FakeSession, _client, signed


def _settings() -> Settings:
    # A stand-in carrying only what dispatch reads, typed as what it stands in for.
    return cast(
        Settings,
        SimpleNamespace(node_api_port=8080, mesh_inference_enabled=True, network_auth_token=None),
    )


def _capture(monkeypatch: pytest.MonkeyPatch, *, stream: bool) -> list[dict[str, Any]]:
    """Route node_dispatch's HTTP client to a handler that records each JSON body."""
    sent: list[dict[str, Any]] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        if stream:
            return httpx.Response(200, content=b'data: {"response": "x", "done": true}\n\n')
        return httpx.Response(200, json={"model": "m", "response": "x"})

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr("scheduler.core.node_dispatch.httpx.AsyncClient", factory)
    return sent


class _Registry:
    def __init__(self, mesh: bool) -> None:
        self.mesh = mesh

    def is_mesh_reachable(self, node_id: str) -> bool:
        return self.mesh

    def get_node_token(self, node_id: str) -> str:
        return TOKEN


@pytest.mark.asyncio
@pytest.mark.parametrize("max_tokens", [7, None])
async def test_http_non_streaming_sends_max_tokens(
    monkeypatch: pytest.MonkeyPatch, max_tokens: int | None
) -> None:
    sent = _capture(monkeypatch, stream=False)

    await node_dispatch.infer_once(
        registry=_Registry(mesh=False),
        settings=_settings(),
        mesh_client=None,
        node_id="n",
        ip_address="10.0.0.5",
        model="m",
        prompt="p",
        max_tokens=max_tokens,
    )

    assert sent[0].get("max_tokens") == max_tokens


@pytest.mark.asyncio
@pytest.mark.parametrize("max_tokens", [7, None])
async def test_http_streaming_sends_max_tokens(
    monkeypatch: pytest.MonkeyPatch, max_tokens: int | None
) -> None:
    sent = _capture(monkeypatch, stream=True)

    stream = await node_dispatch.open_inference_stream(
        registry=_Registry(mesh=False),
        settings=_settings(),
        mesh_client=None,
        node_id="n",
        ip_address="10.0.0.5",
        model="m",
        prompt="p",
        max_tokens=max_tokens,
    )
    await stream.aclose()

    assert sent[0].get("max_tokens") == max_tokens


def _sent_envelope(session: FakeSession) -> MeshInferenceRequest:
    payload = session.calls[0]["payload"]
    return verify_request(payload, node_id=NODE_ID, token=TOKEN)


@pytest.mark.asyncio
async def test_mesh_non_streaming_signs_max_tokens_into_the_request() -> None:
    session = FakeSession([FakeReply(signed(encode_result, "m", "x"))])

    await _client(session).infer(node_id=NODE_ID, token=TOKEN, model="m", prompt="q", max_tokens=7)

    assert _sent_envelope(session).max_tokens == 7


@pytest.mark.asyncio
async def test_mesh_streaming_signs_max_tokens_into_the_request() -> None:
    session = FakeSession([FakeReply(signed(encode_done))])

    stream = await _client(session).open_stream(
        node_id=NODE_ID, token=TOKEN, model="m", prompt="q", max_tokens=7
    )
    await stream.aclose()

    assert _sent_envelope(session).max_tokens == 7


@pytest.mark.asyncio
async def test_dispatch_hands_max_tokens_to_the_mesh_client() -> None:
    session = FakeSession([FakeReply(signed(encode_result, "m", "x"))])

    await node_dispatch.infer_once(
        registry=_Registry(mesh=True),
        settings=_settings(),
        mesh_client=_client(session),
        node_id=NODE_ID,
        ip_address="127.0.0.1",
        model="m",
        prompt="q",
        max_tokens=7,
    )

    assert _sent_envelope(session).max_tokens == 7
