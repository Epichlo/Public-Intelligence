"""Concurrent selections see each other's reservation (M-059619614c, M-4e544052eb,
M-9ac8703896).

`select_node` read every node's dampener at its own await, chose the minimum, and
incremented the winner at another await. With the registry lock contended -- any
store write holds it -- two concurrent selections interleaved: both read 0.0 for
both nodes, both chose the first, and the +0.1 meant to spread the herd was applied
twice to the same node. The read, the choice and the reservation are now one
critical section, so the second selection sees the first one's reservation.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from scheduler.models.heartbeat import Heartbeat
from scheduler.models.node import GPUInfo, Node, NodeStatus
from scheduler.registry.node_registry import NodeRegistry
from scheduler.scheduler.algorithm import Scheduler


def _node(node_id: str) -> Node:
    return Node(
        node_id=node_id,
        hostname=f"host-{node_id}",
        ip_address="10.0.0.1",
        region="us-east-1",
        gpu=GPUInfo(name="A100", vram_total_gb=80.0, vram_available_gb=60.0),
        cpu_cores=32,
        ram_total_gb=128.0,
        available_models=["llama3"],
    )


async def _two_equal_nodes() -> NodeRegistry:
    registry = NodeRegistry()
    for node_id in ("a", "b"):
        await registry.register(_node(node_id))
        await registry.update_heartbeat(
            Heartbeat(
                node_id=node_id,
                timestamp=datetime.now(UTC),
                status=NodeStatus.ONLINE,
                queue_length=0,
                cpu_utilization=0.0,
                ram_available_gb=64.0,
                gpu_utilization=0.0,
                vram_available_gb=40.0,
            )
        )
    return registry


@pytest.mark.asyncio
async def test_concurrent_selections_spread_across_equal_nodes() -> None:
    registry = await _two_equal_nodes()

    # Contend the lock, as a store write in progress does, so both selections queue.
    await registry._lock.acquire()
    picks = [asyncio.create_task(Scheduler(registry).select_node("llama3")) for _ in range(2)]
    await asyncio.sleep(0)
    registry._lock.release()
    chosen = sorted(n.node_id for n in await asyncio.gather(*picks))

    assert chosen == ["a", "b"], f"both selections reserved one node: {chosen}"
    assert await registry.get_dampener("a") == pytest.approx(0.1)
    assert await registry.get_dampener("b") == pytest.approx(0.1)


@pytest.mark.asyncio
async def test_sequential_selection_is_unchanged() -> None:
    """The control: without contention the first pick is `a`, then `b`."""
    registry = await _two_equal_nodes()
    first = await Scheduler(registry).select_node("llama3")
    second = await Scheduler(registry).select_node("llama3")
    assert [first.node_id, second.node_id] == ["a", "b"]
