"""However a streamed completion ends, its node is released and its usage recorded.

Audit findings:
- M-ead5abbb1a: an engine assignment was released only on NodeDispatchError, so a
  node that left the registry after being picked (503) kept its pressure.
- M-08138e8416: on a disconnect the inner SSE generator was left to GC, so the
  transport stayed open until finalisation.
- M-c35dff1de0 / M-c40ed971f0: the meter awaited inside an already-cancelled scope,
  so a disconnect lost the usage record.
- M-bde89299ce: closing a stream that was never iterated did not close the mesh query.
- M-5cd5093e3e: an HTTP node's non-200 surfaced only once iteration began, as an error
  chunk inside a 200.
- M-93d0ad57f2: `data: [DONE]` from a node was relayed as the token "[DONE]".
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, MutableMapping
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER
from scheduler.core import mesh_inference_client as mic
from scheduler.core.config import Settings, get_settings
from scheduler.core.metering import UsageRecord
from scheduler.core.node_dispatch import NodeDispatchError, open_inference_stream
from scheduler.core.rate_limiter import TokenBucketLimiter
from scheduler.main import create_app
from tests.factories import make_node
from tests.test_mesh_inference_client import NODE_ID as MESH_NODE_ID
from tests.test_mesh_inference_client import (
    TOKEN,
    ChunkThenBlockSession,
    _await_drain_tasks_settled,
    _client,
    _record_drain_tasks,  # noqa: F401 -- autouse: the settle helper needs its record
)

NODE_ID = "node-stream-1"


class _Engine:
    """A scheduling engine that always picks `node_id` and counts releases."""

    def __init__(self, node_id: str = NODE_ID) -> None:
        self.node_id = node_id
        self.released = 0

    async def schedule_task(self, _task: dict[str, Any]) -> tuple[str, str]:
        return "tx", self.node_id

    def release_assignment(self, node_id: str, tx_hash: str) -> None:
        assert node_id == self.node_id
        assert tx_hash == "tx"
        self.released += 1


class _Tokens:
    """A token stream that records whether it was closed, iterated or not."""

    def __init__(self, first: str = "Paris") -> None:
        self.first = first
        self.sent = False
        self.closed = False

    def __aiter__(self) -> _Tokens:
        return self

    async def __anext__(self) -> str:
        if not self.sent:
            self.sent = True
            return self.first
        await asyncio.sleep(30)
        raise StopAsyncIteration

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture(scope="module")
def key_pair() -> tuple[rsa.RSAPrivateKey, str]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = (
        private.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    return private, public_pem


@pytest.fixture
def app(key_pair: tuple[rsa.RSAPrivateKey, str]) -> FastAPI:
    _, public_pem = key_pair
    app = create_app(
        jwt_public_key=public_pem,
        rate_limiter=TokenBucketLimiter(capacity=100, refill_rate=100.0),
    )
    app.dependency_overrides[get_settings] = lambda: Settings(network_auth_token="t")
    app.state.registry._nodes[NODE_ID] = make_node(NODE_ID, models=["llama3"])
    app.state.scheduling_engine = _Engine()
    return app


@pytest.fixture
def bearer(key_pair: tuple[rsa.RSAPrivateKey, str]) -> str:
    private, _ = key_pair
    return jwt.encode(
        {
            "sub": "u",
            "tenant_id": "tenant-a",
            "iat": datetime.now(UTC),
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "exp": datetime.now(UTC) + timedelta(minutes=10),
        },
        private,
        algorithm="RS256",
    )


def _slow_meter(app: FastAPI) -> None:
    """A meter whose write suspends, as the SQLite store's does."""
    meter = app.state.usage_meter
    original: Callable[[UsageRecord], Awaitable[UsageRecord]] = meter.record

    async def record(usage: UsageRecord) -> UsageRecord:
        await asyncio.sleep(0.05)
        return await original(usage)

    meter.record = record


async def _wait_for_record(app: FastAPI) -> list[Any]:
    for _ in range(100):
        records: list[Any] = app.state.usage_meter.recent()
        if records:
            return records
        await asyncio.sleep(0.01)
    return []


async def _drive(
    app: FastAPI,
    bearer: str,
    *,
    spec_version: str,
    send_fails_on: str | None = None,
    fail_body_containing: bytes = b"Paris",
) -> None:
    """Call the ASGI app directly, so a disconnect can be staged precisely.

    spec_version < 2.4: Starlette listens for http.disconnect and cancels the stream.
    spec_version 2.4: a failing send raises OSError; `send_fails_on` picks the
    message type that fails ("http.response.start" or "http.response.body").
    """
    body = json.dumps(
        {"model": "llama3", "messages": [{"role": "user", "content": "q"}], "stream": True}
    ).encode()
    first_token_out = asyncio.Event()
    received = 0

    async def receive() -> dict[str, Any]:
        nonlocal received
        received += 1
        if received == 1:
            return {"type": "http.request", "body": body, "more_body": False}
        await first_token_out.wait()
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == send_fails_on and (
            send_fails_on == "http.response.start"
            or fail_body_containing in message.get("body", b"")
        ):
            raise OSError("client went away")
        if b"Paris" in message.get("body", b""):
            first_token_out.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/v1/chat/completions",
        "raw_path": b"/v1/chat/completions",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"authorization", f"Bearer {bearer}".encode()),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    with suppress(Exception):
        await asyncio.wait_for(app(scope, receive, send), timeout=5.0)


async def test_a_disconnect_mid_stream_still_records_usage(app: FastAPI, bearer: str) -> None:
    _slow_meter(app)
    tokens = _Tokens()
    with patch("scheduler.api.openai.open_inference_stream", new=AsyncMock(return_value=tokens)):
        await _drive(app, bearer, spec_version="2.0")

    records = await _wait_for_record(app)
    assert len(records) == 1
    assert records[0].succeeded is False
    assert tokens.closed
    assert app.state.scheduling_engine.released == 1


async def test_a_failed_send_closes_the_stream_before_the_app_returns(
    app: FastAPI, bearer: str
) -> None:
    tokens = _Tokens()
    with patch("scheduler.api.openai.open_inference_stream", new=AsyncMock(return_value=tokens)):
        await _drive(app, bearer, spec_version="2.4", send_fails_on="http.response.body")

    # Checked at once, not after GC finalisation of the abandoned generator.
    assert tokens.closed
    assert app.state.scheduling_engine.released == 1
    assert len(app.state.usage_meter.recent()) == 1


async def test_a_stream_that_never_starts_is_still_closed_released_and_metered(
    app: FastAPI, bearer: str
) -> None:
    tokens = _Tokens()
    with patch("scheduler.api.openai.open_inference_stream", new=AsyncMock(return_value=tokens)):
        await _drive(app, bearer, spec_version="2.4", send_fails_on="http.response.start")

    assert tokens.closed
    assert app.state.scheduling_engine.released == 1
    records = app.state.usage_meter.recent()
    assert len(records) == 1
    assert records[0].succeeded is False


async def test_cancellation_while_opening_the_stream_releases_the_node(
    app: FastAPI, bearer: str
) -> None:
    opening = asyncio.Event()

    async def _hang(**_kwargs: Any) -> None:
        opening.set()
        await asyncio.sleep(30)

    with patch("scheduler.api.openai.open_inference_stream", new=_hang):
        task = asyncio.create_task(_drive(app, bearer, spec_version="2.4"))
        await asyncio.wait_for(opening.wait(), timeout=5.0)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    assert app.state.scheduling_engine.released == 1


def test_a_picked_node_that_has_left_is_released(app: FastAPI, bearer: str) -> None:
    app.state.scheduling_engine = _Engine("ghost-node")
    response = TestClient(app).post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {bearer}"},
        json={"model": "llama3", "messages": [{"role": "user", "content": "q"}]},
    )
    assert response.status_code == 503
    assert app.state.scheduling_engine.released == 1


async def test_a_send_failing_on_the_role_chunk_still_closes_the_stream(
    app: FastAPI, bearer: str
) -> None:
    """M-16d2227ec3: the role chunk was yielded before sse_generator's try/finally.

    A disconnect at that first yield unwound outside the `finally` that closes the
    token stream, so the transport stayed open until GC finalised it.
    """
    tokens = _Tokens()
    with patch("scheduler.api.openai.open_inference_stream", new=AsyncMock(return_value=tokens)):
        await _drive(
            app,
            bearer,
            spec_version="2.4",
            send_fails_on="http.response.body",
            fail_body_containing=b'"role":"assistant"',
        )

    assert tokens.closed
    assert app.state.scheduling_engine.released == 1


def test_an_unexpected_non_streaming_failure_releases_the_node(app: FastAPI, bearer: str) -> None:
    """M-5a37aba02f: only NodeDispatchError released; anything else kept the pressure."""
    with patch("scheduler.api.openai.infer_once", new=AsyncMock(side_effect=RuntimeError("boom"))):
        response = TestClient(app, raise_server_exceptions=False).post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {bearer}"},
            json={"model": "llama3", "messages": [{"role": "user", "content": "q"}]},
        )
    assert response.status_code == 500
    assert app.state.scheduling_engine.released == 1


async def test_closing_an_unread_mesh_stream_closes_the_query() -> None:
    session = ChunkThenBlockSession()
    registry = MagicMock()
    registry.is_mesh_reachable.return_value = True
    registry.get_node_token.return_value = TOKEN
    settings = MagicMock()
    settings.mesh_inference_enabled = True

    known_before = set(mic._drain_tasks)
    stream = await open_inference_stream(
        registry=registry,
        settings=settings,
        mesh_client=_client(session, first_reply_timeout=2.0),
        node_id=MESH_NODE_ID,
        ip_address="127.0.0.1",
        model="llama3",
        prompt="p",
    )
    await stream.aclose()  # never iterated

    assert session.closed.wait(timeout=1.0), "an unread stream left its mesh query open"
    await _await_drain_tasks_settled(known_before)


def _http_node(monkeypatch: pytest.MonkeyPatch, handler: Any) -> MagicMock:
    real = httpx.AsyncClient

    def _client_with_transport(**kwargs: Any) -> httpx.AsyncClient:
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr("scheduler.core.node_dispatch.httpx.AsyncClient", _client_with_transport)
    registry = MagicMock()
    registry.is_mesh_reachable.return_value = False
    registry.get_node_token.return_value = "node-token"
    return registry


async def test_an_http_node_failure_raises_before_any_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _http_node(monkeypatch, lambda _req: httpx.Response(404, text="no such model"))
    settings = MagicMock(node_api_port=8080, mesh_inference_enabled=False)

    with pytest.raises(NodeDispatchError) as raised:
        await open_inference_stream(
            registry=registry,
            settings=settings,
            mesh_client=None,
            node_id=NODE_ID,
            ip_address="127.0.0.1",
            model="llama3",
            prompt="p",
        )
    assert raised.value.status == 502


async def test_an_sse_terminator_is_not_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    body = 'data: {"response": "Hi"}\n\ndata: [DONE]\n\n'
    registry = _http_node(monkeypatch, lambda _req: httpx.Response(200, text=body))
    settings = MagicMock(node_api_port=8080, mesh_inference_enabled=False)

    stream = await open_inference_stream(
        registry=registry,
        settings=settings,
        mesh_client=None,
        node_id=NODE_ID,
        ip_address="127.0.0.1",
        model="llama3",
        prompt="p",
    )
    try:
        tokens = [t async for t in stream]
    finally:
        await stream.aclose()

    assert tokens == ["Hi"]


@pytest.mark.parametrize("stream", [False, True])
def test_a_failed_dispatch_releases_only_its_own_assignment(
    app: FastAPI, bearer: str, stream: bool
) -> None:
    """A NodeDispatchError path reaches `_release()` twice; the second must be a no-op.

    The handler releases before metering the failure, then the outer
    `except BaseException` releases again. `release_assignment` used to pop one timestamp
    per call, so without the once-only guard the second call drops ANOTHER request's
    in-flight count, and the matchmaker ranks a busy node as idle.
    """
    from scheduler.core.engine import SchedulingEngine
    from scheduler.core.matchmaker import CapabilityMatchmaker

    registry = app.state.registry
    engine = SchedulingEngine(registry, CapabilityMatchmaker(registry, canary=app.state.canary))
    app.state.scheduling_engine = engine
    engine.mark_assigned(NODE_ID, "another-request")  # still in flight on this node

    failing = AsyncMock(side_effect=NodeDispatchError("node failed", status=502))
    target = "open_inference_stream" if stream else "infer_once"
    with patch(f"scheduler.api.openai.{target}", new=failing):
        response = TestClient(app).post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {bearer}"},
            json={
                "model": "llama3",
                "messages": [{"role": "user", "content": "q"}],
                "stream": stream,
            },
        )

    assert response.status_code == 502
    failing.assert_awaited_once()
    assert engine.in_flight_pressure(NODE_ID) == 1
