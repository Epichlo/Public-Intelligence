"""GET /api/v1/sandbox/logs/stream delivers events published AFTER it subscribed.

M-1cd5f8dc5e: the only route test put its one event in the backlog and asked for
max_events=1, so it finished from `get_logs()` and never reached the live
subscription loop. These start with an empty backlog, so the only way an event
reaches the caller is through the queue the route subscribed.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any, cast

import pytest

from node.api import control
from node.core.runtime import SandboxLogBuffer


class _ConnectedRequest:
    async def is_disconnected(self) -> bool:
        return False


async def _first_event_after(buffer: SandboxLogBuffer, message: str) -> dict[str, Any]:
    response = await control.stream_sandbox_logs(
        _ConnectedRequest(),  # type: ignore[arg-type]
        max_events=1,
    )
    # Quoted: `memoryview` is subscriptable only from 3.14, and cast() evaluates its
    # first argument at runtime. Unquoted, this raised TypeError on 3.11 and 3.12.
    body = cast("AsyncGenerator[str | bytes | memoryview[int], None]", response.body_iterator)
    first = asyncio.ensure_future(body.__anext__())
    # Let the generator subscribe and drain the (empty) backlog before publishing.
    for _ in range(5):
        await asyncio.sleep(0)
    buffer.add_log(message, stream="stderr", branch="live")
    frame = await asyncio.wait_for(first, timeout=5)
    await body.aclose()
    text = frame if isinstance(frame, str) else bytes(frame).decode()
    assert text.startswith("data: "), text
    parsed: dict[str, Any] = json.loads(text.removeprefix("data: "))
    return parsed


@pytest.mark.anyio
async def test_an_event_published_after_subscribing_is_streamed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buffer = SandboxLogBuffer()
    monkeypatch.setattr(control, "sandbox_log_buffer", buffer)
    event = await _first_event_after(buffer, "published while streaming")
    assert event["entry"]["message"] == "published while streaming"
    assert event["entry"]["stream"] == "stderr"
    assert "published while streaming" in event["log"]


@pytest.mark.anyio
async def test_the_stream_unsubscribes_when_it_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    buffer = SandboxLogBuffer()
    monkeypatch.setattr(control, "sandbox_log_buffer", buffer)
    await _first_event_after(buffer, "x")
    assert buffer._subscribers == []
