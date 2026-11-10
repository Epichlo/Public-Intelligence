"""The registry stays coherent when its store write fails, and after a restart.

- M-790b9ea38d: register put the node in memory before save_node and kept it when
  the save raised, so the running process served a node a restart would forget.
- M-20baab6605 / M-11f82f250a / M-9de377655d: unregister, eviction and clear removed
  nodes from memory, then a failing store write skipped the departure listeners,
  so the engine and the canary kept state for nodes that were gone. The first fix
  fired the listeners anyway, which left the store row to resurrect the node on
  restart; the store is now deleted from first and memory follows only on success.
- M-75719f32c0: load() restored tokens for nodes that are not in the loaded list.
- M-0b787dc409: mark_mesh_reachable admitted ids that are not registered.
"""

from __future__ import annotations

from typing import Any

import pytest

from scheduler.models.node import GPUInfo, Node
from scheduler.registry.node_registry import NodeRegistry

NODE_ID = "node-store-fail"


def _node(node_id: str = NODE_ID) -> Node:
    return Node(
        node_id=node_id,
        hostname="host",
        ip_address="127.0.0.1",
        region="local",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=8,
        ram_total_gb=32.0,
        available_models=["llama3"],
    )


class _Store:
    """Only the methods these paths reach. `fail` makes every write raise."""

    def __init__(self, nodes: list[Node] | None = None, tokens: dict[str, str] | None = None):
        self.nodes = {n.node_id: n for n in nodes or []}
        self.tokens = dict(tokens or {})
        self.fail = False

    def _maybe_fail(self) -> None:
        if self.fail:
            raise OSError("database is locked")

    async def save_node(self, node: Node) -> None:
        self._maybe_fail()
        self.nodes[node.node_id] = node

    async def delete_node(self, node_id: str) -> None:
        self._maybe_fail()
        self.nodes.pop(node_id, None)

    async def clear_nodes(self) -> None:
        self._maybe_fail()
        self.nodes.clear()

    async def load_nodes(self) -> list[Node]:
        return list(self.nodes.values())

    async def load_node_tokens(self) -> dict[str, str]:
        return dict(self.tokens)


async def test_a_failed_save_does_not_leave_the_node_registered() -> None:
    store = _Store()
    store.fail = True
    registry = NodeRegistry(store=store)  # type: ignore[arg-type]

    with pytest.raises(OSError):
        await registry.register(_node())

    assert not await registry.exists(NODE_ID)
    # And it can register once the store recovers, rather than "already registered".
    store.fail = False
    await registry.register(_node())
    assert NODE_ID in store.nodes


async def _registry_with_listener() -> tuple[NodeRegistry, _Store, list[str]]:
    store = _Store()
    registry = NodeRegistry(store=store)  # type: ignore[arg-type]
    await registry.register(_node())
    departed: list[str] = []
    registry.add_departure_listener(departed.append)
    store.fail = True
    return registry, store, departed


@pytest.mark.parametrize("path", ["unregister", "local_unregister_node", "clear"])
async def test_a_failed_store_delete_keeps_the_node_everywhere(path: str) -> None:
    """Memory and store agree after a failed delete, and so does a restart.

    These paths dropped the node from memory before the store delete, so a
    failing delete left a row that resurrected the node on the next restart
    while the running process had already forgotten it. The store is now
    written first: on failure memory keeps the node, no departure is announced
    (nothing departed), and the caller sees the error and can retry.
    """
    registry, store, departed = await _registry_with_listener()
    call: Any = getattr(registry, path)

    with pytest.raises(OSError):
        await (call() if path == "clear" else call(NODE_ID))

    assert await registry.exists(NODE_ID), "memory dropped a node the store still holds"
    assert departed == [], "a departure was announced for a node that did not depart"

    restarted = NodeRegistry(store=store)  # type: ignore[arg-type]
    await restarted.load()
    assert await restarted.exists(NODE_ID)

    # Once the store recovers the same call removes it from both, and announces it.
    store.fail = False
    await (call() if path == "clear" else call(NODE_ID))
    assert not await registry.exists(NODE_ID)
    assert NODE_ID not in store.nodes
    assert departed == [NODE_ID]


async def test_load_restores_only_the_tokens_of_loaded_nodes() -> None:
    store = _Store(nodes=[_node()], tokens={NODE_ID: "kept", "node-gone": "orphan"})
    registry = NodeRegistry(store=store)  # type: ignore[arg-type]

    await registry.load()

    assert registry.get_node_token(NODE_ID) == "kept"
    assert registry.get_node_token("node-gone") is None


async def test_an_unregistered_node_is_not_marked_mesh_reachable() -> None:
    registry = NodeRegistry()
    registry.mark_mesh_reachable("node-never-registered")
    assert registry.is_mesh_reachable("node-never-registered") is False

    # The same id registering later must earn reachability with new traffic.
    await registry.register(_node("node-never-registered"))
    assert registry.is_mesh_reachable("node-never-registered") is False
