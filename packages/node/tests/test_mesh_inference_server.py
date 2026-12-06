"""Tests for the Node's Zenoh inference queryable.

This is the path that makes a node behind NAT reachable: instead of the Scheduler dialling
`http://<ip>:8080/infer`, the node answers queries on the outbound Zenoh session it already
holds. See `specs/node-reachability.md`.

The Zenoh session is faked here so the contract can be asserted without a router. The real
router is exercised in the root suite (`tests/test_mesh_inference_e2e.py`), which is what
pins the behaviour a fake cannot prove -- in particular that a query stays open while an
async reply is produced.
"""

import asyncio
import json
import time
from collections.abc import AsyncGenerator
from typing import Any, NoReturn

import pytest

from node.clients.mesh_inference_server import ZenohInferenceServer
from node.core.configuration import Settings
from node.core.mesh_protocol import encode_request, infer_key_expr, verify_reply
from node.models import InferenceRequest, InferenceResponse

NODE_ID = "node-mesh-server"
TOKEN = "server-side-secret"


class FakeZBytes:
    """Stands in for zenoh's payload wrapper."""

    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    def to_bytes(self) -> bytes:
        return self._raw


class FakeQuery:
    """Records the replies the server sends for one query."""

    def __init__(self, payload: bytes) -> None:
        self.payload = FakeZBytes(payload)
        try:
            self.nonce = str(json.loads(payload)["nonce"])
        except (ValueError, KeyError, TypeError, RecursionError):
            self.nonce = ""  # a garbage query has no nonce to sign over
        self.raw: list[bytes] = []
        self.replies: list[dict[str, Any]] = []
        self.errors: list[str] = []

    # key_expr is unused but kept: this double mirrors Zenoh's Query.reply signature,
    # which the server calls positionally. Dropping it would hide a real argument.
    def reply(self, key_expr: str, payload: bytes) -> None:
        self.raw.append(payload)
        self.replies.append(json.loads(payload.decode("utf-8")))

    def reply_err(self, payload: bytes) -> None:
        self.errors.append(payload.decode("utf-8"))


class FakeQueryable:
    def __init__(self) -> None:
        self.undeclared = False

    def undeclare(self) -> None:
        self.undeclared = True


class FakeSession:
    """Captures the queryable declaration so the test can invoke its callback."""

    def __init__(self) -> None:
        self.key_expr: str | None = None
        self.callback: Any = None
        self.queryable = FakeQueryable()

    # **kwargs absorbs Zenoh's optional declaration arguments; unused by design.
    def declare_queryable(
        self,
        key_expr: str,
        callback: Any,
        **kwargs: Any,
    ) -> FakeQueryable:
        self.key_expr = key_expr
        self.callback = callback
        return self.queryable


class FakeOllama:
    """Minimal stand-in for OllamaClient."""

    def __init__(self, text: str = "generated text", chunks: list[str] | None = None) -> None:
        self.text = text
        self.chunks = chunks if chunks is not None else ["Hel", "lo", "!"]
        self.error: Exception | None = None
        self.seen: list[InferenceRequest] = []

    async def generate(self, request: InferenceRequest) -> InferenceResponse:
        self.seen.append(request)
        if self.error is not None:
            raise self.error
        return InferenceResponse(model=request.model, response=self.text)

    async def generate_stream(self, request: InferenceRequest) -> AsyncGenerator[str, None]:
        self.seen.append(request)
        if self.error is not None:
            raise self.error
        for chunk in self.chunks:
            yield chunk


class PerPromptOllama(FakeOllama):
    """Answers each prompt with its own text, so crossed replies are visible.

    With `overlap=n`, no call returns until n calls are in flight at once. A fake
    that never awaits ran "concurrent" queries one after the other
    (M-0b13360000, M-ed945eaf4e); a server that serialised generation would now
    time the first call out instead.
    """

    def __init__(self, overlap: int = 1) -> None:
        super().__init__()
        self.overlap = overlap
        self.in_flight = 0
        self.max_in_flight = 0
        self._all_in = asyncio.Event()

    async def generate(self, request: InferenceRequest) -> InferenceResponse:
        self.seen.append(request)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.in_flight >= self.overlap:
                self._all_in.set()
            await asyncio.wait_for(self._all_in.wait(), timeout=2.0)
        finally:
            self.in_flight -= 1
        return InferenceResponse(model=request.model, response=f"answer to {request.prompt}")


def _verified(query: FakeQuery) -> list[dict[str, Any]]:
    """Each reply as the Scheduler would accept it: signed for this query (D13)."""
    return [verify_reply(r, node_id=NODE_ID, nonce=query.nonce, token=TOKEN) for r in query.raw]


@pytest.fixture
def settings() -> Settings:
    return Settings(node_id=NODE_ID, network_auth_token=TOKEN)


async def _drain(server: ZenohInferenceServer, query: FakeQuery) -> None:
    """Deliver one query and wait for the server to finish answering it."""
    session = server._session
    assert session is not None
    session.callback(query)
    await server.wait_for_inflight(timeout=5.0)


def _request(**overrides: Any) -> bytes:
    kwargs: dict[str, Any] = {
        "node_id": NODE_ID,
        "model": "llama3",
        "prompt": "hello",
        "stream": False,
        "token": TOKEN,
    }
    kwargs.update(overrides)
    return encode_request(**kwargs)


@pytest.mark.asyncio
async def test_declares_queryable_on_its_own_key(settings: Settings) -> None:
    """The node must serve exactly its own key expression."""
    session = FakeSession()
    server = ZenohInferenceServer(settings, session, FakeOllama())

    server.start()

    assert session.key_expr == infer_key_expr(NODE_ID)
    assert session.callback is not None


@pytest.mark.asyncio
async def test_stop_undeclares_the_queryable(settings: Settings) -> None:
    """A stopped node must stop accepting work."""
    session = FakeSession()
    server = ZenohInferenceServer(settings, session, FakeOllama())
    server.start()

    server.stop()

    assert session.queryable.undeclared is True


@pytest.mark.asyncio
async def test_serves_a_signed_non_streaming_request(settings: Settings) -> None:
    """The happy path: verified request in, Ollama's output back as one reply."""
    session = FakeSession()
    ollama = FakeOllama(text="the completion")
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    query = FakeQuery(_request(prompt="what is 2+2"))
    await _drain(server, query)

    assert _verified(query) == [{"ok": True, "model": "llama3", "response": "the completion"}]
    assert [r.prompt for r in ollama.seen] == ["what is 2+2"]


@pytest.mark.asyncio
async def test_serves_a_streaming_request_as_chunks_then_done(settings: Settings) -> None:
    """Streaming replies must arrive one per chunk, indexed, and be terminated."""
    session = FakeSession()
    ollama = FakeOllama(chunks=["Hel", "lo", "!"])
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    query = FakeQuery(_request(stream=True))
    await _drain(server, query)

    assert _verified(query) == [
        {"ok": True, "i": 0, "chunk": "Hel"},
        {"ok": True, "i": 1, "chunk": "lo"},
        {"ok": True, "i": 2, "chunk": "!"},
        {"ok": True, "done": True},
    ]


@pytest.mark.asyncio
async def test_unsigned_request_is_refused_and_never_reaches_ollama(settings: Settings) -> None:
    """An unauthenticated query must not spend the host's GPU."""
    session = FakeSession()
    ollama = FakeOllama()
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    query = FakeQuery(_request(token="wrong-token"))
    await _drain(server, query)

    assert ollama.seen == [], "unauthenticated mesh query reached the inference backend"
    assert len(query.replies) == 1
    assert query.replies[0]["ok"] is False
    assert query.replies[0]["status"] == 401


@pytest.mark.asyncio
async def test_node_without_a_token_serves_nothing() -> None:
    """Fails closed, matching the HTTP control API."""
    # Builds its own Settings rather than taking the `settings` fixture, which is
    # why the fixture parameter was dropped.
    unconfigured = Settings(node_id=NODE_ID, network_auth_token=None)
    session = FakeSession()
    ollama = FakeOllama()
    server = ZenohInferenceServer(unconfigured, session, ollama)
    server.start()

    query = FakeQuery(_request())
    await _drain(server, query)

    assert ollama.seen == []
    assert query.replies[0]["ok"] is False
    assert query.replies[0]["status"] == 401


@pytest.mark.asyncio
async def test_replayed_request_is_refused(settings: Settings) -> None:
    """The server holds a nonce cache across queries, not per query."""
    session = FakeSession()
    ollama = FakeOllama()
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    payload = _request()
    first = FakeQuery(payload)
    await _drain(server, first)
    second = FakeQuery(payload)
    await _drain(server, second)

    assert first.replies[0]["ok"] is True
    assert second.replies[0]["ok"] is False, "the same signed request was served twice"
    assert len(ollama.seen) == 1


@pytest.mark.asyncio
async def test_missing_model_reports_404_not_500(settings: Settings) -> None:
    """A model the host has not pulled is a client error, not a node fault."""
    from node.clients import OllamaError

    session = FakeSession()
    ollama = FakeOllama()
    ollama.error = OllamaError("model 'nope' not found")
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    query = FakeQuery(_request(model="nope"))
    await _drain(server, query)

    assert query.replies[0]["ok"] is False
    assert query.replies[0]["status"] == 404


@pytest.mark.asyncio
async def test_backend_failure_is_reported_as_an_error_reply(settings: Settings) -> None:
    """A crash mid-inference must produce an error reply, not silence.

    Silence would leave the Scheduler waiting out its timeout and then falling back to
    HTTP, which would fail the same way -- so the caller must be told the node answered.
    """
    from node.clients import OllamaError

    session = FakeSession()
    ollama = FakeOllama()
    ollama.error = OllamaError("ollama is down")
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    query = FakeQuery(_request())
    await _drain(server, query)

    assert query.replies[0]["ok"] is False
    assert query.replies[0]["status"] == 500


@pytest.mark.asyncio
async def test_garbage_payload_does_not_kill_the_queryable(settings: Settings) -> None:
    """A malformed query must be refused, and the server must keep serving."""
    session = FakeSession()
    ollama = FakeOllama()
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    bad = FakeQuery(b"not json at all")
    await _drain(server, bad)
    assert bad.replies[0]["ok"] is False

    good = FakeQuery(_request())
    await _drain(server, good)
    assert good.replies[0]["ok"] is True, "queryable stopped serving after one bad query"


@pytest.mark.asyncio
async def test_concurrent_queries_are_answered_independently(settings: Settings) -> None:
    """Two in-flight queries must not cross-contaminate their replies.

    Both used to get the text "shared", so swapping the replies -- the exact
    cross-contamination named above -- was undetectable; only reply counts were
    checked (audit finding M-9655c79ca0). The model now answers each prompt
    distinctly, and each query must get its own answer.
    """
    session = FakeSession()
    ollama = PerPromptOllama(overlap=2)
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    first = FakeQuery(_request(prompt="one"))
    second = FakeQuery(_request(prompt="two"))
    session.callback(first)
    session.callback(second)
    await server.wait_for_inflight(timeout=5.0)

    assert ollama.max_in_flight == 2, "the two queries never overlapped"

    assert len(first.replies) == 1
    assert len(second.replies) == 1
    assert {r.prompt for r in ollama.seen} == {"one", "two"}
    assert first.replies[0]["response"] == "answer to one"
    assert second.replies[0]["response"] == "answer to two"


@pytest.mark.asyncio
async def test_start_without_a_session_is_a_noop(settings: Settings) -> None:
    """A node whose Zenoh connection was deferred must still boot."""
    server = ZenohInferenceServer(settings, None, FakeOllama())

    server.start()
    # Checked before stop(), which resets the state whatever start() did: asserting
    # only afterwards could not tell a no-op from a start that declared something
    # (M-556aaf0276).
    assert server.is_serving() is False, "start() with no session claims to be serving"
    server.stop()

    assert server.is_serving() is False


@pytest.mark.asyncio
async def test_wait_for_inflight_returns_when_idle(settings: Settings) -> None:
    """Nothing in flight must not block shutdown."""
    session = FakeSession()
    server = ZenohInferenceServer(settings, session, FakeOllama())
    server.start()

    started = time.monotonic()
    await asyncio.wait_for(server.wait_for_inflight(timeout=1.0), timeout=2.0)
    # Promptly, not merely inside the outer bound: a wait that always slept its full
    # 1.0 s inner timeout fitted under the 2.0 s one (M-3ebd8fd52f).
    assert time.monotonic() - started < 0.5, "an idle wait slept toward its timeout"


@pytest.mark.asyncio
async def test_a_failure_for_a_verified_request_is_signed(settings: Settings) -> None:
    """The Scheduler must be able to tell the node's own error from a forged one (D13)."""
    from node.clients import OllamaError

    ollama = FakeOllama()
    ollama.error = OllamaError("model 'nope' not found")
    server = ZenohInferenceServer(settings, FakeSession(), ollama)
    server.start()

    query = FakeQuery(_request())
    await _drain(server, query)

    assert _verified(query) == [{"ok": False, "status": 404, "error": "model 'nope' not found"}]


@pytest.mark.asyncio
async def test_the_refusal_of_an_unverified_request_is_not_signed(settings: Settings) -> None:
    """Signing for a nonce a stranger chose would make the node a signing oracle."""
    server = ZenohInferenceServer(settings, FakeSession(), FakeOllama())
    server.start()

    query = FakeQuery(_request(token="not-the-node-token"))
    await _drain(server, query)

    assert query.replies[0]["ok"] is False
    assert "sig" not in query.replies[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(b'{"v": 1, "x": ' + b"1" * 4301 + b"}", id="4301-digit-int"),
        pytest.param(b'{"v": 1, "x": ' + b"[" * 1_000_000 + b"]" * 1_000_000 + b"}", id="deep"),
    ],
)
async def test_an_undecodable_request_is_answered_with_a_400(
    settings: Settings, raw: bytes
) -> None:
    """json.loads raises ValueError/RecursionError here, not JSONDecodeError.

    Either escaped `_serve` and the query got no reply at all, which the Scheduler reads
    as an unreachable node. It is a malformed request and is refused as one.
    """
    session = FakeSession()
    ollama = FakeOllama()
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    query = FakeQuery(raw)
    await _drain(server, query)

    assert len(query.replies) == 1, "an undecodable request went unanswered"
    assert query.replies[0]["ok"] is False
    assert query.replies[0]["status"] == 400
    assert "sig" not in query.replies[0], "the refusal of an unverified request was signed"
    assert ollama.seen == []


def _request_with(**overrides: Any) -> bytes:
    """A validly signed, fresh request with fields replaced after signing.

    `json.dumps` escapes a lone surrogate as `\\ud800`, so `json.loads` hands it back.
    """
    envelope = json.loads(_request())
    envelope.update(overrides)
    return json.dumps(envelope).encode("ascii")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        pytest.param({"timestamp": 10**400}, 400, id="timestamp-10**400"),
        pytest.param({"nonce": "\ud800"}, 400, id="surrogate-nonce"),
        pytest.param({"model": "\ud800"}, 400, id="surrogate-model"),
        pytest.param({"prompt": "\ud800"}, 400, id="surrogate-prompt"),
        pytest.param({"signature": "\ud800"}, 401, id="surrogate-signature"),
    ],
)
async def test_the_verifiers_requests_get_one_unsigned_refusal(
    settings: Settings, overrides: dict[str, Any], status: int
) -> None:
    """Each raised OverflowError or UnicodeEncodeError and the query got NO reply,
    which the Scheduler reads as silence (independent verifier, D13 third pass)."""
    session = FakeSession()
    ollama = FakeOllama()
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    query = FakeQuery(_request_with(**overrides))
    await _drain(server, query)

    assert len(query.replies) == 1, "a hostile request went unanswered"
    assert query.replies[0]["ok"] is False
    assert query.replies[0]["status"] == status
    assert "sig" not in query.replies[0], "the refusal of an unverified request was signed"
    assert ollama.seen == []


class _ExplodingZBytes:
    def to_bytes(self) -> bytes:
        raise RuntimeError("payload accessor blew up")


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["verify_request", "payload"])
async def test_an_unexpected_failure_while_verifying_still_gets_an_answer(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """Whatever raises before a request is verified, the query is answered, unsigned.

    The contract of `verify_request` is total, but the server must not depend on that
    alone: an exception escaping `_serve` sends no reply, and silence is the one
    outcome the Scheduler treats as "unavailable".
    """
    import node.clients.mesh_inference_server as server_module

    session = FakeSession()
    ollama = FakeOllama()
    server = ZenohInferenceServer(settings, session, ollama)
    server.start()

    query = FakeQuery(_request())
    if where == "verify_request":

        def explode(*_args: Any, **_kwargs: Any) -> NoReturn:
            raise RuntimeError("unexpected")

        monkeypatch.setattr(server_module, "verify_request", explode)
    else:
        query.payload = _ExplodingZBytes()  # type: ignore[assignment]

    await asyncio.wait_for(_drain(server, query), timeout=5.0)

    assert len(query.replies) == 1, "an unexpected failure left the query unanswered"
    assert query.replies[0]["ok"] is False
    assert query.replies[0]["status"] == 500
    assert "sig" not in query.replies[0]
    assert ollama.seen == []
