"""A streaming answer stops when its replies can no longer be sent (M-8b244d7dce).

`_reply` logs and swallows a failed send, and `_serve_stream` kept pulling chunks
from Ollama regardless -- generating, for as long as the model would run, an answer
nobody could receive. A failed send now ends the stream and closes the generator.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import pytest

from node.clients.mesh_inference_server import ZenohInferenceServer
from node.core.configuration import Settings
from node.core.mesh_protocol import encode_request
from node.models import InferenceRequest

NODE_ID = "node-stream-stop"
TOKEN = "stream-stop-token"


class _Session:
    def declare_queryable(self, key_expr: str, callback: Any, **kwargs: Any) -> object:
        self.callback = callback
        return type("Q", (), {"undeclare": lambda self: None})()


class _DeadQuery:
    """The querier is gone: every reply raises."""

    def __init__(self, payload: bytes) -> None:
        self.payload = type("P", (), {"to_bytes": lambda _self: payload})()
        self.attempts = 0

    def reply(self, key_expr: str, payload: bytes) -> None:
        self.attempts += 1
        raise RuntimeError("query already finalised")


class _EndlessOllama:
    def __init__(self) -> None:
        self.produced = 0
        self.closed = False

    async def generate_stream(self, request: InferenceRequest) -> AsyncGenerator[str, None]:
        try:
            while self.produced < 1000:
                self.produced += 1
                await asyncio.sleep(0)
                yield "tok "
        finally:
            self.closed = True


@pytest.mark.asyncio
async def test_a_failed_send_ends_the_stream() -> None:
    session = _Session()
    ollama = _EndlessOllama()
    server = ZenohInferenceServer(
        Settings(node_id=NODE_ID, network_auth_token=TOKEN), session, ollama
    )
    server.start()
    payload = encode_request(
        node_id=NODE_ID, model="llama3", prompt="go on", stream=True, token=TOKEN
    )
    query = _DeadQuery(payload)

    session.callback(query)
    await server.wait_for_inflight(timeout=5.0)

    assert ollama.produced == 1, f"kept generating after the send failed: {ollama.produced}"
    assert ollama.closed, "the Ollama stream was left open"
    assert query.attempts == 1
