"""Eviction re-judges staleness at the moment it removes, and one failure does
not stop the sweep.

- M-3990390722: freshness was read before the awaits that led to the removal, so a
  verified heartbeat arriving in that gap did not stop the eviction.
- M-ab60eddd57: a node that unregistered and re-registered in the same gap was
  evicted as the stale record, inside its new registration's grace.
- M-d6c8335d14: one node's eviction raising aborted the rest of the sweep tick.

The gap needs an await that yields, which the shipped SQLiteStore never does (its
calls are synchronous); `exists` is patched here to suspend and let the other event
happen, as a store that yields would. The removal now passes a predicate that the
registry evaluates under its lock, immediately before deleting.
"""

from __future__ import annotations

import time

import pytest
from structlog.testing import capture_logs

from scheduler.core.zenoh_router import ZenohRouter
from scheduler.models.node import GPUInfo, Node
from scheduler.registry.node_registry import NodeRegistry


def _node(node_id: str) -> Node:
    return Node(
        node_id=node_id,
        hostname="h",
        ip_address="10.0.0.1",
        region="r",
        gpu=GPUInfo(name="g", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=8,
        ram_total_gb=32.0,
        available_models=["m"],
    )


async def _stale_router(*node_ids: str) -> tuple[NodeRegistry, ZenohRouter]:
    registry = NodeRegistry()
    router = ZenohRouter(registry)
    router.node_stale_after_seconds = 60.0
    for node_id in node_ids:
        await registry.register(_node(node_id))
        router._last_verified_heartbeat[node_id] = time.monotonic() - 1000.0
    return registry, router


@pytest.mark.anyio
async def test_a_heartbeat_in_the_gap_stops_the_eviction(monkeypatch: pytest.MonkeyPatch) -> None:
    registry, router = await _stale_router("n1")
    real_exists = registry.exists

    async def exists_then_heartbeat(node_id: str) -> bool:
        present = await real_exists(node_id)
        router._last_verified_heartbeat[node_id] = time.monotonic()  # verified, just now
        return present

    monkeypatch.setattr(registry, "exists", exists_then_heartbeat)
    assert await router._evict_if_stale("n1") is False
    assert await registry.exists("n1"), "a node that just heartbeated was evicted"


@pytest.mark.anyio
async def test_a_heartbeat_in_the_gap_is_reported_as_freshened_not_as_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A node that heartbeated in the gap is healthy; warning that the eviction
    "had no effect" would page an operator about a registry that worked."""
    registry, router = await _stale_router("n1")
    real_exists = registry.exists

    async def exists_then_heartbeat(node_id: str) -> bool:
        present = await real_exists(node_id)
        router._last_verified_heartbeat[node_id] = time.monotonic()
        return present

    monkeypatch.setattr(registry, "exists", exists_then_heartbeat)
    with capture_logs() as logs:
        assert await router._evict_if_stale("n1") is False
    events = [entry["event"] for entry in logs]
    assert "zenoh_node_freshened_before_eviction" in events
    assert "zenoh_node_eviction_had_no_effect" not in events


@pytest.mark.anyio
async def test_a_re_registration_in_the_gap_is_not_evicted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry, router = await _stale_router("n1")
    real_exists = registry.exists

    async def exists_then_reregister(node_id: str) -> bool:
        present = await real_exists(node_id)
        await registry.unregister_node(node_id)
        router._forget_verified_heartbeat(node_id)
        await registry.register(_node(node_id))
        return present

    monkeypatch.setattr(registry, "exists", exists_then_reregister)
    assert await router._evict_if_stale("n1") is False
    assert await registry.exists("n1"), "a fresh registration was evicted as the stale one"


@pytest.mark.anyio
async def test_one_failed_eviction_does_not_stop_the_sweep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry, router = await _stale_router("bad", "good")
    real_unregister = registry.unregister_node

    async def failing_for_bad(node_id: str, **kwargs: object) -> bool:
        if node_id == "bad":
            raise OSError("database is locked")
        return await real_unregister(node_id, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(registry, "unregister_node", failing_for_bad)
    await router._sweep_stale_nodes()
    assert not await registry.exists("good"), "the sweep stopped at the first failure"
    assert await registry.exists("bad")


@pytest.mark.anyio
async def test_a_stale_node_is_still_evicted() -> None:
    """The control."""
    registry, router = await _stale_router("n1")
    assert await router._evict_if_stale("n1") is True
    assert not await registry.exists("n1")
