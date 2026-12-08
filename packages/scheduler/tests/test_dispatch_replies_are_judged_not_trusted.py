"""A node's reply is checked before its fields are used.

Audit findings:
- M-a47d9bd439: `int(reply["status"])` on a node's error reply. A status that is not
  an integer raised ValueError out of the mesh client, and one outside 4xx/5xx (a
  "failure" with status 200) was passed on as the gateway's status.
- M-256d3090f5: the HTTP fallback called `response.json()` unguarded, so a 200 whose
  body was not JSON raised JSONDecodeError, and a JSON list raised AttributeError on
  `.get`, instead of the NodeDispatchError every caller handles.
- M-8910db62c0: a transport error while READING the HTTP stream (a reset, a read
  timeout) escaped as a raw httpx exception rather than NodeDispatchError.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest

from scheduler.core import node_dispatch
from scheduler.core.config import Settings
from scheduler.core.mesh_inference_client import MeshNodeError
from scheduler.core.mesh_protocol import encode_error
from scheduler.core.node_dispatch import NodeDispatchError
from tests.test_mesh_inference_client import NODE_ID, TOKEN, FakeReply, FakeSession, _client, signed


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["teapot", 200, True, None, 99999, 404.5])
async def test_a_bad_status_in_a_node_error_is_a_502(status: Any) -> None:
    session = FakeSession([FakeReply(signed(encode_error, "broken", status=status))])
    with pytest.raises(MeshNodeError) as raised:
        await _client(session).infer(node_id=NODE_ID, token=TOKEN, model="m", prompt="q")
    assert raised.value.status == 502


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["teapot", 200])
async def test_a_bad_status_in_a_streaming_error_is_a_502(status: Any) -> None:
    session = FakeSession([FakeReply(signed(encode_error, "broken", status=status))])
    with pytest.raises(MeshNodeError) as raised:
        await _client(session).open_stream(node_id=NODE_ID, token=TOKEN, model="m", prompt="q")
    assert raised.value.status == 502


@pytest.mark.asyncio
async def test_a_real_node_status_is_kept() -> None:
    session = FakeSession([FakeReply(signed(encode_error, "not found", status=404))])
    with pytest.raises(MeshNodeError) as raised:
        await _client(session).infer(node_id=NODE_ID, token=TOKEN, model="m", prompt="q")
    assert raised.value.status == 404


def _settings() -> Settings:
    # A stand-in carrying only what dispatch reads, typed as what it stands in for.
    return cast(Settings, SimpleNamespace(node_api_port=8080))


def _transport(handler: Any) -> Callable[..., httpx.AsyncClient]:
    real = httpx.AsyncClient

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    return factory


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b"<html>proxy page</html>", b"[1, 2]", b'"text"'])
async def test_a_200_that_is_not_a_json_object_is_a_dispatch_error(
    monkeypatch: pytest.MonkeyPatch, body: bytes
) -> None:
    monkeypatch.setattr(
        "scheduler.core.node_dispatch.httpx.AsyncClient",
        _transport(lambda request: httpx.Response(200, content=body)),
    )
    with pytest.raises(NodeDispatchError) as raised:
        await node_dispatch._http_infer_once(
            settings=_settings(),
            node_id="n",
            ip_address="10.0.0.5",
            model="m",
            prompt="p",
            token="t",
        )
    assert raised.value.status == 502


class _BreaksMidStream(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"response": "one"}\n'
        raise httpx.ReadError("connection reset")

    async def aclose(self) -> None:
        return None


@pytest.mark.asyncio
async def test_a_transport_error_mid_stream_is_a_dispatch_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "scheduler.core.node_dispatch.httpx.AsyncClient",
        _transport(lambda request: httpx.Response(200, stream=_BreaksMidStream())),
    )
    stream = await node_dispatch._open_http_stream(
        settings=_settings(), ip_address="10.0.0.5", model="m", prompt="p", token="t"
    )
    seen = []
    with pytest.raises(NodeDispatchError) as raised:
        async for token in stream:
            seen.append(token)
    assert seen == ["one"]
    assert raised.value.status == 502
