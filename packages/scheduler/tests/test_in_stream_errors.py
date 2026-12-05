"""A failure after a stream has opened is an error event, not model text.

See specs/in-stream-errors.md. Two halves: the Scheduler recognises a failure a
node reports inside its stream, and the gateway tells the requester with an
OpenAI-style `error` event rather than as `delta.content`.
"""

import json
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI

from scheduler.core.node_dispatch import NodeDispatchError, _http_tokens, _iterate_mesh_stream
from tests import test_graceful_degradation as degradation

NODE_ID = degradation.NODE_ID
_app = degradation._app
_complete = degradation._complete
# The same requester key and token the degradation tests use.
key_pair = degradation.key_pair
auth = degradation.auth

OLLAMA_ERROR = {"error": "llama runner process has terminated: signal: killed /opt/models"}
NODE_ERROR = {"ok": False, "status": 502, "error": "Ollama generation failed: boom /srv/x"}


def _sse(body: dict[str, Any]) -> str:
    return f"data: {json.dumps(body)}\n\n"


def _http_response(*frames: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, content="".join(_sse(f) for f in frames).encode("utf-8"))


class _MeshStream:
    def __init__(self, chunks: list[str]) -> None:
        self._chunks = chunks

    def __aiter__(self) -> AsyncIterator[str]:
        return self._generate()

    async def _generate(self) -> AsyncIterator[str]:
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        pass


async def _drain(tokens: AsyncGenerator[str, None]) -> tuple[list[str], NodeDispatchError | None]:
    seen: list[str] = []
    try:
        async for token in tokens:
            seen.append(token)
    except NodeDispatchError as error:
        return seen, error
    return seen, None


@pytest.mark.parametrize("failure", [OLLAMA_ERROR, NODE_ERROR], ids=["ollama", "node"])
async def test_an_error_frame_over_http_is_a_failure_not_a_token(failure: dict[str, Any]) -> None:
    response = _http_response({"response": "Par"}, {"response": "is"}, failure)

    tokens, error = await _drain(_http_tokens(response))

    assert tokens == ["Par", "is"]
    assert error is not None, f"the error frame was delivered as text: {tokens!r}"
    assert error.status == 502
    # The node is untrusted: what it said is logged, not relayed.
    assert "/opt/models" not in error.detail and "/srv/x" not in error.detail


@pytest.mark.parametrize("failure", [OLLAMA_ERROR, NODE_ERROR], ids=["ollama", "node"])
async def test_an_error_frame_over_the_mesh_is_a_failure_not_a_token(
    failure: dict[str, Any],
) -> None:
    stream = _MeshStream([_sse({"response": "Par"}), _sse(failure)])

    tokens, error = await _drain(_iterate_mesh_stream(stream))

    assert tokens == ["Par"]
    assert error is not None, f"the error frame was delivered as text: {tokens!r}"
    assert error.status == 502
    assert "/opt/models" not in error.detail and "/srv/x" not in error.detail


async def test_a_token_that_mentions_an_error_is_still_a_token() -> None:
    """Only a frame with no text is a failure; the model may say the word."""
    response = _http_response({"response": '{"error": "is a word"}', "done": False})

    tokens, error = await _drain(_http_tokens(response))

    assert error is None
    assert tokens == ['{"error": "is a word"}']


def _events(body: str) -> list[Any]:
    events: list[Any] = []
    for line in body.splitlines():
        if line.startswith("data: "):
            data = line[len("data: ") :]
            events.append(data if data == "[DONE]" else json.loads(data))
    return events


def _stream_that_fails_with(error: Exception) -> AsyncMock:
    async def _dying() -> AsyncGenerator[str, None]:
        yield "Paris"
        raise error

    return AsyncMock(return_value=_dying())


def test_a_node_failure_mid_stream_ends_with_an_error_event(
    key_pair: tuple[rsa.RSAPrivateKey, str], auth: dict[str, str]
) -> None:
    client = _app(key_pair)

    with patch(
        "scheduler.api.openai.open_inference_stream",
        new=_stream_that_fails_with(NodeDispatchError(status=502, detail="node vanished")),
    ):
        response = _complete(client, auth, stream=True)
        events = _events(response.text)

    assert response.status_code == 200
    assert events[-1] == {
        "error": {"message": "node vanished", "type": "server_error", "code": None, "param": None}
    }
    assert "[DONE]" not in events
    contents = [
        choice["delta"].get("content") or "" for event in events[:-1] for choice in event["choices"]
    ]
    assert "".join(contents) == "Paris", "the failure was sent as the model's words"
    assert all("error" not in event for event in events[:-1])


def test_an_unexpected_failure_mid_stream_ends_with_an_error_event_that_says_nothing(
    key_pair: tuple[rsa.RSAPrivateKey, str], auth: dict[str, str]
) -> None:
    client = _app(key_pair)

    with patch(
        "scheduler.api.openai.open_inference_stream",
        new=_stream_that_fails_with(RuntimeError("TRACEBACK /srv/internal token=s3cr3t")),
    ):
        body = _complete(client, auth, stream=True).text
        events = _events(body)

    assert events[-1] == {
        "error": {
            "message": "The stream failed with an internal error.",
            "type": "server_error",
            "code": None,
            "param": None,
        }
    }
    assert "s3cr3t" not in body and "TRACEBACK" not in body
    assert "[DONE]" not in events


def test_an_error_frame_from_the_node_credits_nobody(
    key_pair: tuple[rsa.RSAPrivateKey, str], auth: dict[str, str]
) -> None:
    """End to end through the real unframing: the frame used to be content, then [DONE]."""
    client = _app(key_pair)

    async def _from_node(**_: Any) -> AsyncGenerator[str, None]:
        return _http_tokens(_http_response({"response": "Paris"}, OLLAMA_ERROR))

    with patch("scheduler.api.openai.open_inference_stream", new=_from_node):
        response = _complete(client, auth, stream=True)
        events = _events(response.text)

    assert "error" in events[-1], f"no error event: {response.text!r}"
    assert "llama runner" not in response.text
    assert "[DONE]" not in events
    record = cast(FastAPI, client.app).state.usage_meter.recent(node_id=NODE_ID, limit=1)[0]
    assert record.succeeded is False
    assert cast(FastAPI, client.app).state.ledger.balances().get(NODE_ID, 0.0) == 0.0
