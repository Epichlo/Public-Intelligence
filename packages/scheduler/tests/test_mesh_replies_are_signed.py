"""The Scheduler accepts a mesh reply only if the node signed it for this request (D13).

Replies used to be plain JSON, and the Scheduler took whatever answered the query as
the node's output: any mesh peer that could answer, or a router operator, could
return forged completions or errors (M-3afdc606b9, M-365255e071). Every reply is now
an HMAC over its canonical JSON plus the request's nonce, keyed on the node's own
token; an unsigned, forged, tampered, cross-request or repeated reply is a node
failure (502), never data and never a reason to fall back to HTTP.
"""

import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from scheduler.core.mesh_inference_client import MeshInferenceClient, MeshNodeError

NODE_ID = "node-signed-replies"
TOKEN = "the-nodes-own-token"


class _Payload:
    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    def to_bytes(self) -> bytes:
        return self._raw


class _Reply:
    def __init__(self, raw: bytes) -> None:
        self.ok = type("Sample", (), {"payload": _Payload(raw)})()
        self.err = None


class _Session:
    """Answers each query with replies built from that query's own envelope."""

    def __init__(self, *builders: Any) -> None:
        self._builders = builders
        self.nonces: list[str] = []

    def get(self, selector: str, *args: Any, **kwargs: Any) -> Iterator[_Reply]:
        nonce = json.loads(kwargs["payload"])["nonce"]
        self.nonces.append(nonce)
        return iter([_Reply(build(nonce)) for build in self._builders])


def _keys(nonce: str, token: str = TOKEN, node_id: str = NODE_ID) -> dict[str, str]:
    return {"node_id": node_id, "nonce": nonce, "token": token}


def _client(session: Any) -> MeshInferenceClient:
    return MeshInferenceClient(session, first_reply_timeout=0.5)


async def _infer(session: Any) -> dict[str, str]:
    return await _client(session).infer(node_id=NODE_ID, token=TOKEN, model="m", prompt="p")


async def _stream(session: Any) -> list[str]:
    stream = await _client(session).open_stream(node_id=NODE_ID, token=TOKEN, model="m", prompt="p")
    return [chunk async for chunk in stream]


def _unsigned(body: dict[str, Any]) -> Callable[[str], bytes]:
    return lambda _nonce: json.dumps(body).encode()


@pytest.mark.asyncio
async def test_an_unsigned_completion_is_a_node_failure_not_data() -> None:
    """The pre-D13 wire format: what a forging peer sends without the node's token."""
    session = _Session(_unsigned({"ok": True, "model": "m", "response": "forged"}))
    with pytest.raises(MeshNodeError) as excinfo:
        await _infer(session)
    assert excinfo.value.status == 502


@pytest.mark.asyncio
async def test_an_unsigned_error_is_a_node_failure_with_its_status_replaced() -> None:
    """A forged ok:false must not choose the status the requester sees."""
    session = _Session(_unsigned({"ok": False, "status": 404, "error": "no such model"}))
    with pytest.raises(MeshNodeError) as excinfo:
        await _infer(session)
    assert excinfo.value.status == 502


@pytest.mark.asyncio
async def test_an_unsigned_chunk_mid_stream_fails_the_stream() -> None:
    from scheduler.core.mesh_protocol import encode_chunk, encode_done

    # Terminated properly, so only the forged chunk can fail this stream.
    session = _Session(
        lambda n: encode_chunk(0, "real", **_keys(n)),
        _unsigned({"ok": True, "i": 1, "chunk": "forged"}),
        lambda n: encode_done(**_keys(n)),
    )
    with pytest.raises(MeshNodeError) as excinfo:
        await _stream(session)
    assert excinfo.value.status == 502


@pytest.mark.asyncio
async def test_a_correctly_signed_reply_is_returned() -> None:
    from scheduler.core.mesh_protocol import encode_result

    session = _Session(lambda n: encode_result("m", "genuine", **_keys(n)))
    assert await _infer(session) == {"model": "m", "response": "genuine"}


@pytest.mark.asyncio
async def test_a_signed_stream_is_returned() -> None:
    from scheduler.core.mesh_protocol import encode_chunk, encode_done

    session = _Session(
        lambda n: encode_chunk(0, "a", **_keys(n)),
        lambda n: encode_chunk(1, "b", **_keys(n)),
        lambda n: encode_done(**_keys(n)),
    )
    assert await _stream(session) == ["a", "b"]


@pytest.mark.asyncio
async def test_a_reply_signed_with_another_token_is_refused() -> None:
    """An impostor peer holds its own token, not this node's (M-365255e071)."""
    from scheduler.core.mesh_protocol import encode_result

    session = _Session(lambda n: encode_result("m", "x", **_keys(n, token="impostor")))
    with pytest.raises(MeshNodeError) as excinfo:
        await _infer(session)
    assert excinfo.value.status == 502


@pytest.mark.asyncio
async def test_a_reply_signed_by_another_node_is_refused() -> None:
    from scheduler.core.mesh_protocol import encode_result

    session = _Session(lambda n: encode_result("m", "x", **_keys(n, node_id="node-other")))
    with pytest.raises(MeshNodeError):
        await _infer(session)


@pytest.mark.asyncio
async def test_a_reply_replayed_from_another_request_is_refused() -> None:
    """Genuinely signed by the node, but for a different nonce (M-3afdc606b9)."""
    from scheduler.core.mesh_protocol import encode_result

    captured = encode_result("m", "old answer", **_keys("an-earlier-requests-nonce"))
    session = _Session(lambda _n: captured)
    with pytest.raises(MeshNodeError) as excinfo:
        await _infer(session)
    assert excinfo.value.status == 502


@pytest.mark.asyncio
async def test_a_tampered_reply_is_refused() -> None:
    from scheduler.core.mesh_protocol import encode_result

    def tampered(nonce: str) -> bytes:
        body = json.loads(encode_result("m", "genuine", **_keys(nonce)))
        body["response"] = "edited in transit"
        return json.dumps(body).encode()

    with pytest.raises(MeshNodeError):
        await _infer(_Session(tampered))


@pytest.mark.asyncio
async def test_a_repeated_signed_chunk_is_refused() -> None:
    """A replayed chunk of the same stream verifies; delivering it twice must not."""
    from scheduler.core.mesh_protocol import encode_chunk, encode_done

    session = _Session(
        lambda n: encode_chunk(0, "a", **_keys(n)),
        lambda n: encode_chunk(1, "b", **_keys(n)),
        lambda n: encode_chunk(1, "b", **_keys(n)),
        lambda n: encode_done(**_keys(n)),
    )
    with pytest.raises(MeshNodeError) as excinfo:
        await _stream(session)
    assert excinfo.value.status == 502


class _RecordingSession(_Session):
    def __init__(self, *builders: Any) -> None:
        super().__init__(*builders)
        self.payloads: list[bytes] = []
        self.replies: list[bytes] = []

    def get(self, selector: str, *args: Any, **kwargs: Any) -> Iterator[_Reply]:
        self.payloads.append(kwargs["payload"])
        nonce = json.loads(kwargs["payload"])["nonce"]
        raw = [build(nonce) for build in self._builders]
        self.replies.extend(raw)
        return iter([_Reply(r) for r in raw])


@pytest.mark.asyncio
async def test_the_token_crosses_the_mesh_in_neither_direction() -> None:
    """M-8e03a8befd: the query carries an HMAC proof, never the token, and so do replies."""
    from scheduler.core.mesh_protocol import encode_result

    session = _RecordingSession(lambda n: encode_result("m", "ok", **_keys(n)))
    await _infer(session)

    assert session.payloads and session.replies
    for wire in (*session.payloads, *session.replies):
        assert TOKEN.encode() not in wire


class _ReplyErr:
    """A zenoh `reply_err`: the payload is whatever the sender chose, and nothing signs it."""

    def __init__(self, message: bytes = b"node unavailable, use HTTP") -> None:
        self.ok = None
        self.err = _Payload(message)


class _ErrSession:
    def get(self, selector: str, *args: Any, **kwargs: Any) -> Iterator[_ReplyErr]:
        return iter([_ReplyErr()])


@pytest.mark.asyncio
async def test_an_unauthenticated_reply_err_is_a_node_failure_not_a_fallback() -> None:
    """Any mesh peer can answer a query with `reply_err`, and our node never sends one.

    Read as "node unavailable" it was an attacker-controlled switch to HTTP: a
    forged reply could not steer traffic (D13), but a forged *error* could. It is
    now what every other unauthenticated reply is -- a 502, not MeshUnavailableError.
    """
    with pytest.raises(MeshNodeError) as excinfo:
        await _infer(_ErrSession())
    assert excinfo.value.status == 502


@pytest.mark.asyncio
async def test_an_unauthenticated_reply_err_before_the_first_chunk_is_a_node_failure() -> None:
    with pytest.raises(MeshNodeError) as excinfo:
        await _stream(_ErrSession())
    assert excinfo.value.status == 502
