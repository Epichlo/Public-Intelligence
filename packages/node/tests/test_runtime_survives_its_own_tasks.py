"""The node runtime survives a failing background task and says what it assumed.

- M-3c81c159b6: `_model_refresh_loop` called `_refresh_model_catalogue` unguarded,
  so one unexpected exception ended the refresh task silently, for good.
- M-bffdf8488a: `stop()` awaited each background task suppressing only
  CancelledError, so a task that had died with any other exception re-raised it in
  `stop()` and skipped the rest of shutdown (telemetry, Zenoh, the mesh server).
- M-6ce0206e36: an unresolvable hostname silently became 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import logging
import socket
from unittest.mock import AsyncMock, MagicMock

import pytest

from node.core.configuration import Settings
from node.runtime import Runtime


def _runtime(**settings: object) -> Runtime:
    zenoh = MagicMock()
    ollama = AsyncMock()
    ollama.list_models = AsyncMock(return_value=[])
    return Runtime(
        settings=Settings(node_id="node-tasks", region="local", **settings),  # type: ignore[arg-type]
        scheduler_client=AsyncMock(),
        ollama_client=ollama,
        zenoh_client=zenoh,
    )


@pytest.mark.anyio
async def test_one_failed_refresh_does_not_end_the_refresh_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_sleep = asyncio.sleep

    async def no_wait(_seconds: float) -> None:
        await real_sleep(0)

    monkeypatch.setattr("node.runtime.async_sleep", no_wait)
    runtime = _runtime()
    runtime.is_running = True
    runtime.registration_status = "registered"
    calls = 0

    async def refresh() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("cache invalidation blew up")
        if calls >= 3:
            runtime.is_running = False

    runtime._refresh_model_catalogue = refresh  # type: ignore[method-assign]
    await asyncio.wait_for(runtime._model_refresh_loop(), timeout=5.0)
    assert calls >= 3, f"the loop ended after the first failure ({calls} call)"


@pytest.mark.anyio
async def test_stop_finishes_even_if_a_task_died_with_an_error() -> None:
    runtime = _runtime()
    runtime.is_running = True

    async def died() -> None:
        raise RuntimeError("refresh task crashed earlier")

    task = asyncio.ensure_future(died())
    await asyncio.sleep(0)
    runtime.model_refresh_task = task

    await runtime.stop()

    assert runtime.model_refresh_task is None
    runtime.zenoh_client.stop.assert_called_once()


def test_an_unresolvable_hostname_is_reported(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = _runtime(hostname="no-such-host.invalid")

    def fail(_name: str) -> str:
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(socket, "gethostbyname", fail)
    with caplog.at_level(logging.WARNING):
        assert runtime._resolve_ip() == "127.0.0.1"
    assert any("no-such-host.invalid" in r.getMessage() for r in caplog.records)
