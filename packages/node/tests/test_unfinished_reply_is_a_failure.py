"""A streamed reply Ollama never finished is a failure, not an answer.

Ollama ends every complete reply with a `"done": true` line. A stream that just
stops -- Ollama killed, the socket closed half-way -- used to end the node's stream
normally, so the developer got a cut-off answer and `[DONE]`, and the host was
credited. These tests drive the real `ollama` client over a real loopback socket
against a server that misbehaves on purpose. See specs/unfinished-reply-is-a-failure.md.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import pytest

from node.clients import OllamaClient, OllamaError
from node.core.configuration import Settings
from node.models import InferenceRequest

PARTIAL = [
    {"model": "m", "response": "Hello", "done": False},
    {"model": "m", "response": " wor", "done": False},
]
FINAL = {"model": "m", "response": "", "done": True}


def _chunk(obj: dict[str, object]) -> bytes:
    line = (json.dumps(obj) + "\n").encode()
    return f"{len(line):x}\r\n".encode() + line + b"\r\n"


async def _serve(lines: list[dict[str, object]], terminate: bool) -> AsyncIterator[str]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        length = 0
        for header in head.decode("latin-1").split("\r\n"):
            name, _, value = header.partition(":")
            if name.strip().lower() == "content-length":
                length = int(value.strip())
        await reader.readexactly(length)
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\n"
            b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
        )
        for line in lines:
            writer.write(_chunk(line))
        if terminate:
            writer.write(b"0\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.close()
        await server.wait_closed()


async def _collect(host: str) -> tuple[list[str], BaseException | None]:
    client = OllamaClient(Settings(ollama_host=host))
    received: list[str] = []
    try:
        async for frame in client.generate_stream(InferenceRequest(model="m", prompt="hi")):
            received.append(frame)
    except OllamaError as error:
        return received, error
    return received, None


@pytest.mark.anyio
async def test_a_reply_that_ends_cleanly_without_done_is_a_failure() -> None:
    async for host in _serve(PARTIAL, terminate=True):
        received, error = await _collect(host)

    assert len(received) == 2, "the text that did arrive is still delivered first"
    assert isinstance(error, OllamaError)
    assert "done" in str(error) or "finish" in str(error)


@pytest.mark.anyio
async def test_a_dropped_connection_is_a_failure() -> None:
    async for host in _serve(PARTIAL, terminate=False):
        received, error = await _collect(host)

    assert isinstance(error, OllamaError)
    assert len(received) <= 2


@pytest.mark.anyio
async def test_a_finished_reply_is_a_success() -> None:
    async for host in _serve([*PARTIAL, FINAL], terminate=True):
        received, error = await _collect(host)

    assert error is None
    assert len(received) == 3
    assert json.loads(received[-1].removeprefix("data: "))["done"] is True


@pytest.mark.anyio
async def test_nothing_is_needed_after_the_done_line() -> None:
    """A server that drops the socket right after `done: true` gave a whole answer."""
    async for host in _serve([*PARTIAL, FINAL], terminate=False):
        received, error = await _collect(host)

    assert len(received) == 3
    assert error is None
