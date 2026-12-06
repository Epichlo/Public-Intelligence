"""What a node says when it fails goes to the log, never to the requester.

A node is an untrusted party. Its HTTP error body was already withheld
(`_node_failed`, M-83f6e7c911), but its mesh error was not: the `error` string of a
signed `{"ok": false}` reply became `MeshNodeError(str(error))`, then
`NodeDispatchError(str(e))`, then the requester's `detail` or in-stream `error`
event. The node sends `f"Node inference failed: {e}"`, so exception text from a
host's machine reached whoever sent the request (independent verifier, 92302ee).

Each test sends a node failure carrying a marker through the real gateway route
and, on the mesh, the real `MeshInferenceClient` verifying a really signed reply.
"""

import json
from collections.abc import AsyncIterator, Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from scheduler.core.mesh_inference_client import MeshInferenceClient
from scheduler.core.mesh_protocol import encode_chunk, encode_error
from scheduler.main import app
from tests import test_mesh_dispatch_routing as routing
from tests.responses import HTTPResponse

client = routing.client
key_pair = routing.key_pair

MARKER = "LEAK-7f3a /Users/host/.ollama/models"
NODE_SAID = f"Node inference failed: {MARKER}"

CHAT = {"model": "llama3", "messages": [{"role": "user", "content": "hi"}]}


class _OkReply:
    def __init__(self, raw: bytes) -> None:
        self.err = None
        self.ok = type("Sample", (), {})()
        self.ok.payload = type("Payload", (), {"to_bytes": lambda _self: raw})()


def _mesh_node_that_fails(*, after_chunks: int = 0, status: int = 500) -> MeshInferenceClient:
    """The real client over a session whose node signs N chunks and then an error."""

    class _Session:
        def get(self, *args: Any, payload: bytes, **kwargs: Any) -> Iterator[_OkReply]:
            keys = {
                "node_id": routing.NODE_ID,
                "nonce": json.loads(payload)["nonce"],
                "token": routing.NODE_TOKEN,
            }
            replies = [encode_chunk(i, "Par", **keys) for i in range(after_chunks)]
            replies.append(encode_error(NODE_SAID, status=status, **keys))
            return iter([_OkReply(raw) for raw in replies])

    return MeshInferenceClient(_Session(), first_reply_timeout=5.0)


def _post(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str], *, stream: bool
) -> HTTPResponse:
    private_key, _ = key_pair
    return client.post(
        "/v1/chat/completions",
        json={**CHAT, "stream": stream},
        headers=routing.bearer(private_key),
    )


def _refused(response: HTTPResponse, status: int) -> None:
    assert response.status_code == status, response.text
    assert MARKER not in response.text, f"the node's text reached the requester: {response.text}"
    assert "Node inference failed" not in response.text
    assert response.json()["detail"], "the requester is still told that the node failed"


def test_a_mesh_failure_is_not_relayed_by_a_completion(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    routing._register_node(mesh_reachable=True)
    app.state.mesh_client = _mesh_node_that_fails()

    _refused(_post(client, key_pair, stream=False), 500)


def test_a_mesh_failure_before_the_first_token_is_not_relayed_by_a_stream(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    routing._register_node(mesh_reachable=True)
    app.state.mesh_client = _mesh_node_that_fails()

    _refused(_post(client, key_pair, stream=True), 500)


def test_a_mesh_failure_after_the_first_token_is_not_relayed_by_a_stream(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    routing._register_node(mesh_reachable=True)
    app.state.mesh_client = _mesh_node_that_fails(after_chunks=2)

    response = _post(client, key_pair, stream=True)

    assert response.status_code == 200, response.text
    assert '"content":"Par"' in response.text, "the tokens before the failure were lost"
    last = json.loads(response.text.strip().splitlines()[-1][len("data: ") :])
    assert last["error"]["message"], "the stream did not end with an error event"
    assert MARKER not in response.text, f"the node's text reached the requester: {response.text}"
    assert "Node inference failed" not in response.text
    assert "[DONE]" not in response.text


def _infer(client: TestClient, key_pair: Any) -> HTTPResponse:
    """`/infer` with a valid requester credential. Since D20 (merged with this file's
    branch) it is 410 Gone and dispatches nothing, so the node never gets to speak."""
    private_key, _ = key_pair
    return client.post(
        "/infer",
        json={"model": "llama3", "prompt": "hello"},
        headers=routing.bearer(private_key),
    )


def test_a_mesh_failure_is_not_relayed_by_the_infer_route(
    client: TestClient, key_pair: Any
) -> None:
    routing._register_node(mesh_reachable=True)
    mesh = _mesh_node_that_fails()
    app.state.mesh_client = mesh

    with patch.object(mesh, "infer", new=AsyncMock(side_effect=AssertionError("dispatched"))):
        _refused(_infer(client, key_pair), 410)


def test_the_status_a_mesh_node_reports_is_kept(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    """Only the text is withheld. An unpulled model is still the node's 404."""
    routing._register_node(mesh_reachable=True)
    app.state.mesh_client = _mesh_node_that_fails(status=404)

    _refused(_post(client, key_pair, stream=False), 404)


def _http_failure() -> MagicMock:
    response = MagicMock()
    response.status_code = 500
    response.text = NODE_SAID
    return response


class _HTTPStream:
    def __init__(self, status_code: int, lines: list[str]) -> None:
        self.status_code = status_code
        self._lines = lines

    async def __aenter__(self) -> "_HTTPStream":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def aread(self) -> bytes:
        return "\n".join(self._lines).encode("utf-8")

    async def aiter_lines(self) -> AsyncIterator[str]:
        for line in self._lines:
            yield line


def test_an_http_failure_is_not_relayed_by_a_completion(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    routing._register_node(mesh_reachable=False)

    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_http_failure())):
        _refused(_post(client, key_pair, stream=False), 502)


def test_an_http_failure_before_the_first_token_is_not_relayed_by_a_stream(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str]
) -> None:
    routing._register_node(mesh_reachable=False)
    stream = MagicMock(return_value=_HTTPStream(500, [NODE_SAID]))

    with patch("httpx.AsyncClient.stream", new=stream):
        _refused(_post(client, key_pair, stream=True), 502)


@pytest.mark.parametrize(
    "frame",
    [{"ok": False, "status": 500, "error": NODE_SAID}, {"error": NODE_SAID}],
    ids=["node", "ollama"],
)
def test_an_http_failure_after_the_first_token_is_not_relayed_by_a_stream(
    client: TestClient, key_pair: tuple[rsa.RSAPrivateKey, str], frame: dict[str, Any]
) -> None:
    routing._register_node(mesh_reachable=False)
    lines = ['{"response": "Par"}', json.dumps(frame)]

    with patch("httpx.AsyncClient.stream", new=MagicMock(return_value=_HTTPStream(200, lines))):
        response = _post(client, key_pair, stream=True)

    assert response.status_code == 200, response.text
    assert '"content":"Par"' in response.text
    last = json.loads(response.text.strip().splitlines()[-1][len("data: ") :])
    assert last["error"]["message"]
    assert MARKER not in response.text, f"the node's text reached the requester: {response.text}"


def test_an_http_failure_is_not_relayed_by_the_infer_route(
    client: TestClient, key_pair: Any
) -> None:
    routing._register_node(mesh_reachable=False)

    post = AsyncMock(return_value=_http_failure())
    with patch("httpx.AsyncClient.post", new=post):
        _refused(_infer(client, key_pair), 410)
    post.assert_not_called()
