"""Tasks the router spawns from Zenoh callbacks are held until they finish.

M-696a37f858 / M-5fa64312ea: the task returned by asyncio.create_task was thrown
away and `_background_tasks` was never used, so the loop held only a weak reference
to an in-flight heartbeat or telemetry task -- which asyncio documents may be
garbage-collected before it completes.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import zenoh

from scheduler.core.zenoh_router import ZenohRouter
from scheduler.registry.node_registry import NodeRegistry


class _Payload:
    def to_string(self) -> str:
        return "{}"


class _Sample:
    payload = _Payload()
    key_expr = "public-intelligence/net/node-x/heartbeat"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("callback", "handler"),
    [("_on_heartbeat", "_process_heartbeat"), ("_on_telemetry", "_process_telemetry")],
)
async def test_a_spawned_task_is_held_until_it_finishes(callback: str, handler: str) -> None:
    config = zenoh.Config()
    config.insert_json5("scouting/multicast/enabled", "false")
    router = ZenohRouter(NodeRegistry(), config=config)
    router._loop = asyncio.get_running_loop()

    release = asyncio.Event()

    async def _hold(*_args: Any) -> None:
        await release.wait()

    setattr(router, handler, _hold)
    getattr(router, callback)(_Sample())
    await asyncio.sleep(0.01)

    assert len(router._background_tasks) == 1, "the in-flight task has no strong reference"

    release.set()
    await asyncio.sleep(0.01)
    assert not router._background_tasks, "a finished task was not released"
