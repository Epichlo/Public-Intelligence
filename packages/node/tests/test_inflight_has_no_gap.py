"""A query handed to the loop is visible to `wait_for_inflight` from the start.

M-d7f923f450: `_on_query` scheduled the coroutine, and only then added its future to
`_inflight`. A shutdown snapshot taken in that gap found nothing pending and
returned, so stop() could close the session under a request being answered. The
schedule and the add now happen under `_inflight_lock`, which the snapshot takes, so
no snapshot can fall between them.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
from typing import Any

import pytest

from node.clients.mesh_inference_server import ZenohInferenceServer
from node.core.configuration import Settings


class _Session:
    def declare_queryable(self, key_expr: str, callback: Any, **kwargs: Any) -> object:
        self.callback = callback
        return type("Q", (), {"undeclare": lambda self: None})()


class _Query:
    payload = type("P", (), {"to_bytes": lambda self: b"{}"})()

    def reply(self, key_expr: str, payload: bytes) -> None:
        pass


@pytest.mark.asyncio
async def test_no_snapshot_can_fall_between_schedule_and_track(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session()
    server = ZenohInferenceServer(
        Settings(node_id="node-gap", network_auth_token="tok"), session, object()
    )
    server.start()

    real = asyncio.run_coroutine_threadsafe
    in_the_gap: list[tuple[bool, bool]] = []

    def scheduling(coro: Any, loop: asyncio.AbstractEventLoop) -> concurrent.futures.Future[Any]:
        future = real(coro, loop)
        # The instant after scheduling: could a snapshot run now and miss it?
        in_the_gap.append((future in server._inflight, server._inflight_lock.locked()))
        return future

    monkeypatch.setattr(
        "node.clients.mesh_inference_server.asyncio.run_coroutine_threadsafe", scheduling
    )
    await asyncio.to_thread(session.callback, _Query())
    await server.wait_for_inflight(timeout=5.0)

    assert in_the_gap, "the query was never scheduled"
    tracked, guarded = in_the_gap[0]
    assert tracked or guarded, (
        "the future was scheduled but neither tracked nor guarded by _inflight_lock: "
        "a wait_for_inflight snapshot here returns with the query still running"
    )
