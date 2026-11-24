"""The gateway must actually dispatch over the mesh for a mesh-reachable node.

This is the test that would have caught ROADMAP 1.1 being broken. Every existing green
test proxies over HTTP to `ip_address`, which is `127.0.0.1` for every installer-provisioned
node -- so the Scheduler dialled itself and no remote node ever served a request.

The assertions here are deliberately negative as well as positive: it is not enough that the
mesh client was called, HTTP must *not* have been dialled. A path that tried the mesh and
then quietly fell back to a loopback address would satisfy a weaker test while leaving the
bug in place.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER
from scheduler.core.config import Settings, get_settings
from scheduler.core.mesh_inference_client import MeshNodeError, MeshUnavailableError
from scheduler.core.rate_limiter import TokenBucketLimiter
from scheduler.main import app
from scheduler.models.heartbeat import Heartbeat
from scheduler.models.node import GPUInfo, Node, NodeStatus

NODE_ID = "node-mesh-dispatch"
NODE_TOKEN = "dispatch-node-token"
# The fleet admission secret. An unconfigured fleet token refuses everyone, so a
# suite that exercises dispatch routing (not admission) configures one and
# presents it on every request by default.
FLEET_TOKEN = "dispatch-fleet-token"


@pytest.fixture(scope="module")
def key_pair() -> tuple[rsa.RSAPrivateKey, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )
    return private_key, public_pem


class FakeMeshStream:
    def __init__(self, chunks: list[str], fail_after: Exception | None = None) -> None:
        self._chunks = list(chunks)
        self._fail_after = fail_after

    def __aiter__(self) -> "FakeMeshStream":
        return self

    async def __anext__(self) -> str:
        if self._chunks:
            return self._chunks.pop(0)
        if self._fail_after is not None:
            raise self._fail_after
        raise StopAsyncIteration

    async def aclose(self) -> None:
        # The real MeshStream has one (mesh_inference_client.MeshStream.aclose), and
        # the dispatcher now closes the stream whether or not it was iterated.
        self._chunks.clear()


class FakeMeshClient:
    """Records what it was asked to do and returns a scripted outcome."""

    def __init__(
        self,
        *,
        result: dict[str, str] | None = None,
        chunks: list[str] | None = None,
        raises: Exception | None = None,
        stream_fail_after: Exception | None = None,
    ) -> None:
        self.result = result or {"model": "llama3", "response": "from the mesh"}
        self.chunks = chunks if chunks is not None else ["mesh ", "tokens"]
        self.raises = raises
        self.stream_fail_after = stream_fail_after
        self.calls: list[dict[str, Any]] = []

    async def infer(self, **kwargs: Any) -> dict[str, str]:
        self.calls.append({"kind": "infer", **kwargs})
        if self.raises is not None:
            raise self.raises
        return self.result

    async def open_stream(self, **kwargs: Any) -> FakeMeshStream:
        self.calls.append({"kind": "stream", **kwargs})
        if self.raises is not None:
            raise self.raises
        return FakeMeshStream(self.chunks, self.stream_fail_after)


def _register_node(mesh_reachable: bool) -> None:
    registry = app.state.registry
    registry._nodes.clear()
    registry._heartbeats.clear()
    registry._telemetry.clear()
    registry._node_tokens.clear()
    registry._mesh_nodes.clear()

    registry._nodes[NODE_ID] = Node(
        node_id=NODE_ID,
        hostname="host-1",
        # The value every installer-provisioned node registers. Dialling it is the bug.
        ip_address="127.0.0.1",
        region="us-east",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=16,
        ram_total_gb=64.0,
        available_models=["llama3"],
    )
    # Set directly, like `_nodes` and `_heartbeats` above: this helper is synchronous
    # and the public setter became async when it grew a store write (ROADMAP 2.1).
    registry._node_tokens[NODE_ID] = NODE_TOKEN
    # `/infer` selects through `Scheduler.select_node`, which ignores nodes with no
    # heartbeat, so one is needed for that route to reach dispatch at all.
    registry._heartbeats[NODE_ID] = Heartbeat(
        node_id=NODE_ID,
        timestamp=datetime.now(UTC),
        status=NodeStatus.ONLINE,
        queue_length=0,
        cpu_utilization=10.0,
        ram_available_gb=32.0,
        gpu_utilization=5.0,
        vram_available_gb=20.0,
    )
    if mesh_reachable:
        registry.mark_mesh_reachable(NODE_ID)


@pytest.fixture
def client(key_pair: tuple[rsa.RSAPrivateKey, str]) -> TestClient:
    _, public_pem = key_pair
    # `app` is shared by every file in the suite: everything set here, and the
    # registry the tests fill, is put back in the teardown (M-b4c86ddcad).
    state = app.state
    registry = state.registry
    saved = {name: getattr(state, name, _ABSENT) for name in ("jwt_public_key", "rate_limiter")}
    saved_engine = getattr(registry, "consensus_engine", _ABSENT)
    saved_registry = [
        (table, dict(table))
        for table in (
            registry._nodes,
            registry._heartbeats,
            registry._telemetry,
            registry._node_tokens,
        )
    ]
    saved_mesh = set(registry._mesh_nodes)
    app.state.jwt_public_key = public_pem
    app.state.rate_limiter = TokenBucketLimiter(capacity=50, refill_rate=50.0)

    consensus = MagicMock()
    consensus.is_active.return_value = False
    app.state.registry.consensus_engine = consensus

    # Overriding (and REMOVING, in the teardown) rather than mutating the cached
    # settings: this module-level `app` is shared by every file in the suite, and
    # an override left behind would silently reconfigure theirs.
    app.dependency_overrides[get_settings] = lambda: Settings(network_auth_token=FLEET_TOKEN)
    try:
        yield TestClient(app, headers={"X-Network-Auth-Token": FLEET_TOKEN})
    finally:
        app.dependency_overrides.pop(get_settings, None)
        if saved_engine is _ABSENT:
            if hasattr(registry, "consensus_engine"):
                del registry.consensus_engine
        else:
            registry.consensus_engine = saved_engine
        for table, contents in saved_registry:
            table.clear()
            table.update(contents)
        registry._mesh_nodes.clear()
        registry._mesh_nodes.update(saved_mesh)
        app.state.mesh_client = None
        for name, value in saved.items():
            if value is _ABSENT:
                if hasattr(state, name):
                    delattr(state, name)
            else:
                setattr(state, name, value)


_ABSENT = object()


def bearer(private_key: rsa.RSAPrivateKey) -> dict[str, str]:
    token = jwt.encode(
        {
            "sub": "u",
            "tenant_id": "tenant-a",
            "iat": datetime.now(UTC),
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "exp": datetime.now(UTC) + timedelta(minutes=10),
        },
        private_key,
        algorithm="RS256",
    )
    return {"Authorization": f"Bearer {token}"}


def _http_ok() -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"response": "from http", "model": "llama3"}
    resp.text = ""
    return resp


class _FakeHTTPStream:
    def __init__(self, **kwargs: Any) -> None:
        self.status_code = 200

    async def __aenter__(self) -> "_FakeHTTPStream":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def aiter_lines(self):
        yield '{"response": "from http"}'


def test_mesh_reachable_node_is_served_over_the_mesh(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """The whole point of 1.1: no HTTP dial for a node that lives on the mesh."""
    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    mesh = FakeMeshClient(result={"model": "llama3", "response": "served over zenoh"})
    app.state.mesh_client = mesh

    http_post = AsyncMock(side_effect=lambda *a, **k: _http_ok())
    with patch("httpx.AsyncClient.post", new=http_post):
        response = client.post(
            "/v1/chat/completions",
            json={"model": "llama3", "messages": [{"role": "user", "content": "hi"}]},
            headers=bearer(private_key),
        )

    assert response.status_code == 200, response.text
    assert response.json()["choices"][0]["message"]["content"] == "served over zenoh"
    assert http_post.await_count == 0, (
        "the Scheduler dialled HTTP for a mesh-reachable node; that dial goes to "
        "127.0.0.1, which is the Scheduler itself"
    )
    assert mesh.calls[0]["node_id"] == NODE_ID
    assert mesh.calls[0]["token"] == NODE_TOKEN


def test_node_not_on_the_mesh_still_uses_http(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """Containerised and same-host deployments must keep working."""
    private_key, _ = key_pair
    _register_node(mesh_reachable=False)
    mesh = FakeMeshClient()
    app.state.mesh_client = mesh

    http_post = AsyncMock(side_effect=lambda *a, **k: _http_ok())
    with patch("httpx.AsyncClient.post", new=http_post):
        response = client.post(
            "/v1/chat/completions",
            json={"model": "llama3", "messages": [{"role": "user", "content": "hi"}]},
            headers=bearer(private_key),
        )

    assert response.status_code == 200, response.text
    assert response.json()["choices"][0]["message"]["content"] == "from http"
    assert mesh.calls == [], "queried the mesh for a node never seen on it"
    assert http_post.await_count == 1


def test_mesh_silence_falls_back_to_http(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """Reachability is observed, not proof the queryable exists. Silence must not 502."""
    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    app.state.mesh_client = FakeMeshClient(raises=MeshUnavailableError("no queryable answered"))

    http_post = AsyncMock(side_effect=lambda *a, **k: _http_ok())
    with patch("httpx.AsyncClient.post", new=http_post):
        response = client.post(
            "/v1/chat/completions",
            json={"model": "llama3", "messages": [{"role": "user", "content": "hi"}]},
            headers=bearer(private_key),
        )

    assert response.status_code == 200, response.text
    assert response.json()["choices"][0]["message"]["content"] == "from http"
    assert http_post.await_count == 1, "mesh went silent and nothing fell back to HTTP"


def test_node_error_over_the_mesh_does_not_fall_back(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """The node answered. Retrying over HTTP would hide a real 404 behind a vague error."""
    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    app.state.mesh_client = FakeMeshClient(
        raises=MeshNodeError("model 'llama3' not found", status=404)
    )

    http_post = AsyncMock(side_effect=lambda *a, **k: _http_ok())
    with patch("httpx.AsyncClient.post", new=http_post):
        response = client.post(
            "/v1/chat/completions",
            json={"model": "llama3", "messages": [{"role": "user", "content": "hi"}]},
            headers=bearer(private_key),
        )

    assert response.status_code == 404, response.text
    assert "not found" in response.text
    assert http_post.await_count == 0, "fell back to HTTP after the node reported an error"


def test_an_injected_reply_err_cannot_force_the_http_fallback(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """The real mesh client, a session answering only with an unsigned `reply_err`.

    That is what any peer on the mesh can send. If it meant "unavailable", the peer
    would choose the transport -- a downgrade to HTTP on demand (decision D13).
    """
    from scheduler.core.mesh_inference_client import MeshInferenceClient

    class _ReplyErr:
        ok = None
        err = type("Payload", (), {"to_bytes": lambda self: b"go use http"})()

    class _InjectingSession:
        def get(self, *args: Any, **kwargs: Any) -> Any:
            return iter([_ReplyErr()])

    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    app.state.mesh_client = MeshInferenceClient(_InjectingSession(), first_reply_timeout=2.0)

    http_post = AsyncMock(side_effect=lambda *a, **k: _http_ok())
    with patch("httpx.AsyncClient.post", new=http_post):
        response = client.post(
            "/v1/chat/completions",
            json={"model": "llama3", "messages": [{"role": "user", "content": "hi"}]},
            headers=bearer(private_key),
        )

    assert response.status_code == 502, response.text
    assert http_post.await_count == 0, "an unauthenticated reply_err steered dispatch to HTTP"


# Present replies that json.loads cannot decode, and whose failure is NOT a
# JSONDecodeError: a 4301-digit integer is a plain ValueError (the int/str conversion
# limit), and nesting past the stack is a RecursionError. Each once escaped verify_reply,
# reached the drain's catch-all as MeshUnavailableError, and fell back to HTTP -- so any
# mesh peer could force the downgrade D13 forbids.
#
# Each entry builds the reply from the query it answers, `(nonce, stream) -> bytes`.
# The oversized one is the size bound, and it must be the ONLY thing refusing it: it is
# validly signed for the query's nonce with the node's real token, so with the bound
# removed it would be accepted as the node's completion. An unsigned oversized body
# was refused as "unsigned" either way, so that case could not see the bound at all.
def _oversized_but_validly_signed(nonce: str, stream: bool) -> bytes:
    from scheduler.core.mesh_protocol import MAX_PAYLOAD_BYTES, encode_chunk, encode_result

    text = "a" * MAX_PAYLOAD_BYTES
    keys = {"node_id": NODE_ID, "nonce": nonce, "token": NODE_TOKEN}
    return encode_chunk(0, text, **keys) if stream else encode_result("llama3", text, **keys)


_UNDECODABLE_REPLIES = [
    pytest.param(
        lambda _n, _s: b'{"ok": true, "response": ' + b"1" * 4301 + b"}", id="4301-digit-int"
    ),
    pytest.param(
        lambda _n, _s: b'{"ok": true, "x": ' + b"[" * 1_000_000 + b"]" * 1_000_000 + b"}",
        id="deep",
    ),
    pytest.param(_oversized_but_validly_signed, id="oversized"),
]

_ReplyFactory = Callable[[str, bool], bytes]


def _injecting_session(make_reply: _ReplyFactory) -> Any:
    """A session whose only answer to a query is the bytes `make_reply` builds for it."""

    class _InjectingSession:
        def get(self, *args: Any, payload: bytes, **kwargs: Any) -> Any:
            request = json.loads(payload)
            return iter([_InjectedOkReply(make_reply(request["nonce"], request["stream"]))])

    return _InjectingSession()


class _InjectedOkReply:
    """A zenoh `ok` reply carrying whatever bytes an injecting peer chose."""

    def __init__(self, raw: bytes) -> None:
        self.err = None
        self.ok = type("Sample", (), {})()
        self.ok.payload = type("Payload", (), {"to_bytes": lambda _self: raw})()


@pytest.mark.parametrize("raw", _UNDECODABLE_REPLIES)
def test_an_undecodable_reply_cannot_force_the_http_fallback(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str], raw: _ReplyFactory
) -> None:
    """A reply that is present but cannot be decoded is a 502, never silence (D13)."""
    from scheduler.core.mesh_inference_client import MeshInferenceClient

    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    app.state.mesh_client = MeshInferenceClient(_injecting_session(raw), first_reply_timeout=5.0)

    http_post = AsyncMock(side_effect=lambda *a, **k: _http_ok())
    with patch("httpx.AsyncClient.post", new=http_post):
        response = client.post(
            "/v1/chat/completions",
            json={"model": "llama3", "messages": [{"role": "user", "content": "hi"}]},
            headers=bearer(private_key),
        )

    assert response.status_code == 502, response.text
    assert http_post.await_count == 0, "an undecodable reply steered dispatch to HTTP"


@pytest.mark.parametrize("raw", _UNDECODABLE_REPLIES)
def test_an_undecodable_first_chunk_cannot_force_the_http_stream_fallback(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str], raw: _ReplyFactory
) -> None:
    from scheduler.core.mesh_inference_client import MeshInferenceClient

    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    app.state.mesh_client = MeshInferenceClient(_injecting_session(raw), first_reply_timeout=5.0)

    http_stream = MagicMock(side_effect=lambda *a, **k: _FakeHTTPStream())
    with patch("httpx.AsyncClient.stream", new=http_stream):
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "llama3",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
            headers=bearer(private_key),
        )

    assert response.status_code == 502, response.text
    assert http_stream.call_count == 0, "an undecodable first chunk steered dispatch to HTTP"


def test_streaming_is_served_over_the_mesh(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    app.state.mesh_client = FakeMeshClient(chunks=["mesh ", "stream ", "works"])

    http_stream = MagicMock(side_effect=lambda *a, **k: _FakeHTTPStream())
    with (
        patch("httpx.AsyncClient.stream", new=http_stream),
        client.stream(
            "POST",
            "/v1/chat/completions",
            json={
                "model": "llama3",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
            headers=bearer(private_key),
        ) as response,
    ):
        body = "".join(response.iter_text())

    assert "mesh " in body and "stream " in body and "works" in body
    assert http_stream.call_count == 0, "streamed over HTTP for a mesh-reachable node"


def test_a_mesh_stream_failing_mid_flight_is_an_error_not_a_replay(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """Once tokens have gone out, a failure must show as one, over the same stream.

    `stream_fail_after` was never passed, so the mid-stream path had no test
    (M-34a9638927). Falling back to HTTP here would replay the answer from the
    start; ending cleanly would make a truncated answer look complete.
    """
    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    app.state.mesh_client = FakeMeshClient(
        chunks=["mesh ", "half "], stream_fail_after=MeshNodeError("node died", status=502)
    )

    http_stream = MagicMock(side_effect=lambda *a, **k: _FakeHTTPStream())
    with (
        patch("httpx.AsyncClient.stream", new=http_stream),
        client.stream(
            "POST",
            "/v1/chat/completions",
            json={
                "model": "llama3",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
            headers=bearer(private_key),
        ) as response,
    ):
        body = "".join(response.iter_text())

    assert "mesh " in body and "half " in body, body
    assert "error" in body.lower(), f"the failure is not visible in the stream: {body!r}"
    assert "[DONE]" not in body, f"a failed stream ended like a complete one: {body!r}"
    assert http_stream.call_count == 0, "a stream already under way was replayed over HTTP"


def test_streaming_falls_back_to_http_before_the_first_chunk(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """Fallback is only safe while nothing has been sent, so it must happen here."""
    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    app.state.mesh_client = FakeMeshClient(raises=MeshUnavailableError("silence"))

    http_stream = MagicMock(side_effect=lambda *a, **k: _FakeHTTPStream())
    with (
        patch("httpx.AsyncClient.stream", new=http_stream),
        client.stream(
            "POST",
            "/v1/chat/completions",
            json={
                "model": "llama3",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
            headers=bearer(private_key),
        ) as response,
    ):
        body = "".join(response.iter_text())

    assert "from http" in body
    assert http_stream.call_count == 1, "streaming did not fall back to HTTP"


def test_streaming_node_error_before_any_chunk_is_reported_not_retried(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """A model the host has not pulled must surface as a 404, not a fallback attempt."""
    private_key, _ = key_pair
    _register_node(mesh_reachable=True)
    app.state.mesh_client = FakeMeshClient(
        raises=MeshNodeError("model 'llama3' not found", status=404)
    )

    http_stream = MagicMock(side_effect=lambda *a, **k: _FakeHTTPStream())
    with patch("httpx.AsyncClient.stream", new=http_stream):
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": "llama3",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
            headers=bearer(private_key),
        )

    assert response.status_code == 404, response.text
    assert http_stream.call_count == 0


def test_schedule_infer_route_uses_the_mesh(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """`/infer` is a second proxy-to-node path and must not be left on HTTP alone.

    Scope on ROADMAP 0.1 grew for exactly this reason: fixing only `openai.py` shipped
    half a feature.
    """
    _register_node(mesh_reachable=True)
    mesh = FakeMeshClient(result={"model": "llama3", "response": "mesh infer"})
    app.state.mesh_client = mesh

    http_post = AsyncMock(side_effect=lambda *a, **k: _http_ok())
    with patch("httpx.AsyncClient.post", new=http_post):
        response = client.post("/infer", json={"model": "llama3", "prompt": "hello"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["node_id"] == NODE_ID
    assert body["result"]["response"] == "mesh infer"
    assert http_post.await_count == 0, "/infer dialled HTTP for a mesh-reachable node"


def test_schedule_infer_falls_back_to_http(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    _register_node(mesh_reachable=True)
    app.state.mesh_client = FakeMeshClient(raises=MeshUnavailableError("silence"))

    http_post = AsyncMock(side_effect=lambda *a, **k: _http_ok())
    with patch("httpx.AsyncClient.post", new=http_post):
        response = client.post("/infer", json={"model": "llama3", "prompt": "hello"})

    assert response.status_code == 200, response.text
    assert response.json()["result"]["response"] == "from http"
    assert http_post.await_count == 1
