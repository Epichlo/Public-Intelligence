"""A streamed request for a model Ollama does not have is an HTTP 404, as unstreamed.

M-cc161b8fcb: `generate_stream` is an async generator, so calling it raised nothing
and the route's `except OllamaError` (404 for "not found") could never run. The
failure surfaced on the first chunk, after the 200 and the SSE headers had gone
out, as an in-band 502 frame -- so the same missing model was a 404 unstreamed and
a 200 streamed. The route now takes the first chunk before answering.

M-89da34fc5e: taking that chunk opens Ollama's stream, so a response that is never
sent must still close it.
"""

from collections.abc import AsyncGenerator, Iterator, MutableMapping
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from node.api.inference import get_ollama_client, infer
from node.clients import OllamaError
from node.core.completion_cache import CompletionCache
from node.main import app
from node.models import InferenceRequest


class _Missing:
    async def generate_stream(self, request: Any) -> AsyncGenerator[str, None]:
        raise OllamaError(f"Model '{request.model}' was not found on the Ollama server.")
        yield ""  # pragma: no cover -- makes this an async generator, like the real one


class _Broken:
    async def generate_stream(self, request: Any) -> AsyncGenerator[str, None]:
        raise OllamaError("Ollama generation failed with status code 500: boom")
        yield ""  # pragma: no cover


class _Tracked:
    def __init__(self) -> None:
        self.closed = False

    async def generate_stream(self, request: Any) -> AsyncGenerator[str, None]:
        try:
            yield 'data: {"response": "one", "done": false}\n\n'
            yield 'data: {"response": "two", "done": true}\n\n'
        finally:
            self.closed = True


@pytest.fixture
def client_for(request: pytest.FixtureRequest) -> Iterator[TestClient]:
    stub = request.param()
    app.dependency_overrides[get_ollama_client] = lambda: stub
    try:
        with (
            patch("node.main.Runtime", return_value=AsyncMock()),
            TestClient(app) as client,
        ):
            yield client
    finally:
        app.dependency_overrides.pop(get_ollama_client, None)


@pytest.mark.parametrize("client_for", [_Missing], indirect=True)
def test_a_streamed_unknown_model_is_a_404(client_for: TestClient) -> None:
    response = client_for.post("/infer", json={"model": "nope", "prompt": "hi", "stream": True})
    assert response.status_code == 404, response.text
    assert "was not found" in response.json()["detail"]


@pytest.mark.parametrize("client_for", [_Broken], indirect=True)
def test_a_stream_that_fails_before_its_first_chunk_is_a_500(client_for: TestClient) -> None:
    response = client_for.post("/infer", json={"model": "m", "prompt": "hi", "stream": True})
    assert response.status_code == 500, response.text


@pytest.mark.parametrize("client_for", [_Tracked], indirect=True)
def test_a_good_stream_still_streams_every_chunk(client_for: TestClient) -> None:
    response = client_for.post("/infer", json={"model": "m", "prompt": "hi", "stream": True})
    assert response.status_code == 200
    assert '"one"' in response.text
    assert '"two"' in response.text


@pytest.mark.anyio
async def test_a_response_that_is_never_sent_still_closes_the_stream() -> None:
    stub = _Tracked()
    response = await infer(
        InferenceRequest(model="m", prompt="hi", stream=True),
        stub,  # type: ignore[arg-type]
        CompletionCache(),
    )
    assert not stub.closed  # the first chunk is taken, so Ollama's stream is open

    async def receive() -> dict[str, Any]:
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        raise OSError("client went away before the headers")

    with pytest.raises((OSError, ClientDisconnect)):  # starlette wraps the OSError
        await response(  # type: ignore[operator]
            {"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send
        )
    assert stub.closed, "the primed Ollama stream was left open"
