"""The node runtime's start/stop and catalogue bookkeeping hold under interleaving.

Audit findings M-157bffb5ec (TelemetryEmitter.stop wiped a task a concurrent start
had just created), M-387a444736 (stop during start still started every background
service), M-df6b896314 (a non-SchedulerError ended the registration retry silently),
M-66610d4389 (startup never recorded model digests, so the first re-pull was
missed), M-5ddd2c86b8 (a refresh with no digest erased the previous one), and
M-facd5d768c (concurrent starts; not reproduced -- pinned here).
"""

import asyncio
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from node.core.completion_cache import CompletionCache
from node.core.configuration import Settings
from node.core.telemetry import TelemetryEmitter
from node.models import ModelInfo
from node.models.gpu_info import GPUInfo, cpu_only_gpu
from node.runtime import Runtime


def _settings() -> Settings:
    return Settings(node_id="test-node", hostname="localhost", region="local")


def _model(digest: str | None) -> list[ModelInfo]:
    return [
        ModelInfo(
            name="mistral:latest", size_gb=4.1, family="mistral", context_length=8192, digest=digest
        )
    ]


def _runtime(**overrides: Any) -> Runtime:
    zenoh = MagicMock()
    zenoh.session = None
    kwargs: dict[str, Any] = {
        "settings": _settings(),
        "scheduler_client": AsyncMock(),
        "ollama_client": AsyncMock(),
        "zenoh_client": zenoh,
    }
    kwargs.update(overrides)
    return Runtime(**kwargs)


@pytest.mark.anyio
async def test_a_start_during_stop_keeps_its_task() -> None:
    # A token, so the loop stays alive and stop() really suspends on it.
    emitter = TelemetryEmitter("n", zenoh_session=MagicMock(), auth_token="t", interval=60.0)
    emitter.start()

    stopping = asyncio.create_task(emitter.stop())
    await asyncio.sleep(0)  # stop() is now awaiting the cancelled task
    emitter.start()
    await stopping

    assert emitter.is_running
    assert emitter.task is not None
    assert not emitter.task.done()
    await emitter.stop()


@pytest.mark.anyio
async def test_stop_during_start_starts_nothing() -> None:
    gate = asyncio.Event()

    async def _slow_list() -> list[ModelInfo]:
        await gate.wait()
        return []

    runtime = _runtime()
    cast(AsyncMock, runtime.ollama_client).list_models = _slow_list

    with patch("node.runtime.detect_gpu", new=AsyncMock(return_value=_gpu())):
        starting = asyncio.create_task(runtime.start())
        await asyncio.sleep(0)
        await runtime.stop()
        gate.set()
        await starting

    assert runtime.is_running is False
    assert runtime.heartbeat_task is None
    assert runtime.model_refresh_task is None
    cast(MagicMock, runtime.zenoh_client).start.assert_not_called()
    cast(AsyncMock, runtime.scheduler_client).register.assert_not_called()


@pytest.mark.anyio
async def test_stop_during_registration_unregisters_after_it_lands() -> None:
    """stop() while register() is in flight: its unregister can land FIRST.

    The Scheduler then processes the late registration and believes the node is
    live. start() must unregister again once register() returns, and start nothing.
    """
    gate = asyncio.Event()
    calls: list[str] = []

    async def _slow_register(_info: Any) -> bool:
        await gate.wait()
        calls.append("register")
        return True

    async def _unregister(_node_id: str) -> None:
        calls.append("unregister")

    runtime = _runtime()
    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(return_value=[])
    cast(AsyncMock, runtime.scheduler_client).register = _slow_register
    cast(AsyncMock, runtime.scheduler_client).unregister = _unregister

    with patch("node.runtime.detect_gpu", new=AsyncMock(return_value=_gpu())):
        starting = asyncio.create_task(runtime.start())
        for _ in range(10):
            await asyncio.sleep(0)
        assert runtime.node_info is not None, "start() never reached registration"
        await runtime.stop()
        gate.set()
        await starting

    assert calls == ["unregister", "register", "unregister"]
    assert runtime.is_running is False
    assert runtime.heartbeat_task is None
    assert runtime.model_refresh_task is None
    cast(MagicMock, runtime.zenoh_client).start.assert_not_called()


@pytest.mark.anyio
async def test_an_unexpected_registration_error_is_logged_and_retried(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = _runtime()
    runtime.is_running = True
    runtime.node_info = MagicMock()
    attempts = 0

    async def _attempt(_info: Any) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("unexpected")
        runtime.registration_status = "registered"

    monkeypatch.setattr(runtime, "_attempt_registration", _attempt)
    with patch("node.runtime.async_sleep", new=AsyncMock()):
        await asyncio.wait_for(runtime._registration_retry_loop(), timeout=5.0)

    assert attempts == 2
    assert runtime.registration_status == "registered"
    assert any("unexpected" in r.getMessage() or r.exc_info for r in caplog.records)


@pytest.mark.anyio
async def test_a_repull_before_the_first_refresh_invalidates() -> None:
    cache = CompletionCache()
    runtime = _runtime(completion_cache=cache)
    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(
        return_value=_model("sha256:aaa")
    )

    with patch("node.runtime.detect_gpu", new=AsyncMock(return_value=_gpu())):
        await runtime.start()
    try:
        cache.insert("mistral:latest", "q", "old weights")
        cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(
            return_value=_model("sha256:bbb")
        )
        await runtime._refresh_model_catalogue()
        assert cache.lookup("mistral:latest", "q") is None
    finally:
        await runtime.stop()


@pytest.mark.parametrize("gap", ["no-digest", "absent"])
@pytest.mark.anyio
async def test_a_refresh_that_sees_no_digest_does_not_forget_the_last_one(gap: str) -> None:
    cache = CompletionCache()
    runtime = _runtime(completion_cache=cache)

    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(
        return_value=_model("sha256:aaa")
    )
    await runtime._refresh_model_catalogue()
    cache.insert("mistral:latest", "q", "old weights")

    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(
        return_value=_model(None) if gap == "no-digest" else []
    )
    await runtime._refresh_model_catalogue()

    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(
        return_value=_model("sha256:bbb")
    )
    await runtime._refresh_model_catalogue()

    assert cache.lookup("mistral:latest", "q") is None


@pytest.mark.anyio
async def test_concurrent_starts_start_once() -> None:
    runtime = _runtime()
    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(return_value=[])
    with patch("node.runtime.detect_gpu", new=AsyncMock(return_value=_gpu())):
        await asyncio.gather(runtime.start(), runtime.start())
    try:
        assert cast(AsyncMock, runtime.ollama_client).list_models.await_count == 1
        assert cast(AsyncMock, runtime.scheduler_client).register.await_count == 1
    finally:
        await runtime.stop()


def _gpu() -> GPUInfo:
    return cpu_only_gpu()
