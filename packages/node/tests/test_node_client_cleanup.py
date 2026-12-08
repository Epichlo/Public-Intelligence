"""Node-side resources released on every path, and byte accounting that adds up.

- M-68c86fda3b: re-inserting a cached key added the new entry's bytes without
  subtracting the old entry's, so bytes_used drifted up and evicted early.
- M-53e55d02e4: a declare that raised after zenoh.open dropped the session
  reference without closing it.
- M-1d8aca3b17: an undeclare that raised in stop() skipped the publisher's
  undeclare and the session close.
- M-ea16cbd99e: Ollama's streaming response was left for GC to close when the
  consumer stopped early.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from node.clients import OllamaClient
from node.clients.zenoh_heartbeat import ZenohHeartbeatClient
from node.core.completion_cache import CompletionCache
from node.core.configuration import Settings
from node.models import InferenceRequest


def test_reinserting_a_key_counts_its_bytes_once() -> None:
    single = CompletionCache()
    single.insert("m", "p", "second answer")

    cache = CompletionCache()
    cache.insert("m", "p", "first, longer answer")
    cache.insert("m", "p", "second answer")

    assert cache.bytes_used == single.bytes_used


@pytest.fixture
def settings() -> Settings:
    return Settings(
        node_id="node-cleanup",
        hostname="localhost",
        region="local",
        network_auth_token="per-install-credential-for-tests",
    )


def test_a_failed_declare_closes_the_session_it_opened(settings: Settings) -> None:
    client = ZenohHeartbeatClient(settings)
    with patch("zenoh.open") as mock_open:
        session = MagicMock()
        mock_open.return_value = session
        publisher = session.declare_publisher.return_value
        session.liveliness.return_value.declare_token.side_effect = RuntimeError("no route")

        client.start()

    assert client.session is None
    publisher.undeclare.assert_called_once()
    session.close.assert_called_once()


def test_a_failing_token_undeclare_still_closes_publisher_and_session(
    settings: Settings,
) -> None:
    client = ZenohHeartbeatClient(settings)
    with patch("zenoh.open") as mock_open:
        session = MagicMock()
        mock_open.return_value = session
        publisher = session.declare_publisher.return_value
        token = session.liveliness.return_value.declare_token.return_value
        token.undeclare.side_effect = RuntimeError("session already dead")
        client.start()

        client.stop()

    publisher.undeclare.assert_called_once()
    session.close.assert_called_once()
    assert client.session is None
    assert client.publisher is None
    assert client.liveliness_token is None


@pytest.mark.anyio
async def test_stopping_a_stream_early_closes_ollamas_response() -> None:
    closed: list[bool] = []

    async def response() -> object:
        try:
            yield {"model": "m", "response": "a", "done": False}
            yield {"model": "m", "response": "b", "done": False}
        finally:
            closed.append(True)

    mock_client = AsyncMock()
    mock_client.generate.return_value = response()
    client = OllamaClient(Settings(ollama_host="http://mock-ollama:11434"), client=mock_client)

    stream = client.generate_stream(InferenceRequest(model="m", prompt="p", stream=True))
    await stream.__anext__()
    await stream.aclose()

    assert closed == [True], "the response was left for garbage collection to close"
