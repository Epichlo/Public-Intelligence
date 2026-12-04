"""The node runtime releases what it started, and its log fan-out is bounded.

- M-f2c4d9c3a3 / M-2ac6aa6f09: each sandbox-log subscriber queue was unbounded.
- M-1b1b090cee: start() failing late left its Zenoh session, telemetry emitter
  and registration up behind a node reporting itself stopped.
"""

from __future__ import annotations

from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from node.core.configuration import Settings
from node.core.runtime import SandboxLogBuffer
from node.models.gpu_info import cpu_only_gpu
from node.runtime import Runtime


def test_a_subscriber_that_stops_reading_holds_at_most_the_buffer_size() -> None:
    """M-f2c4d9c3a3 / M-2ac6aa6f09: each subscriber queue was unbounded.

    A connected client that reads slower than a sandbox logs grew its queue without
    limit. It is now bounded like the ring buffer; a full queue drops new entries
    for that subscriber, and the buffer keeps the history.
    """
    buffer = SandboxLogBuffer(maxlen=10)
    queue = buffer.subscribe()
    for i in range(100):
        buffer.add_log(f"line {i}")

    assert queue.qsize() == 10
    assert len(buffer.get_logs()) == 10


def _runtime_with_a_mesh_session() -> Runtime:
    zenoh = MagicMock()
    zenoh.session = MagicMock()
    ollama = AsyncMock()
    ollama.list_models = AsyncMock(return_value=[])
    return Runtime(
        settings=Settings(node_id="node-cleanup", hostname="localhost", region="local"),
        scheduler_client=AsyncMock(),
        ollama_client=ollama,
        zenoh_client=zenoh,
    )


@pytest.mark.anyio
async def test_a_failed_start_tears_down_what_it_had_started() -> None:
    """M-1b1b090cee: start() failing late only set is_running=False and re-raised.

    The Zenoh session, the telemetry emitter's task and the registration it had
    already made all stayed up behind a node reporting itself stopped.
    """
    runtime = _runtime_with_a_mesh_session()
    server = MagicMock()
    server.start.side_effect = RuntimeError("queryable declare failed")
    server.wait_for_inflight = AsyncMock()

    with (
        patch("node.runtime.detect_gpu", new=AsyncMock(return_value=cpu_only_gpu())),
        patch("node.runtime.ZenohInferenceServer", return_value=server),
        pytest.raises(RuntimeError, match="queryable declare failed"),
    ):
        await runtime.start()

    assert runtime.is_running is False
    assert runtime.registration_status == "failed"
    cast(MagicMock, runtime.zenoh_client).stop.assert_called_once()
    assert runtime.telemetry_emitter is None
    cast(AsyncMock, runtime.scheduler_client).unregister.assert_awaited_once_with("node-cleanup")
