"""A credential write cannot interleave with an unregister (M-80a1919154,
M-a04d0990d9, M-53cf8163ac).

`set_node_token` wrote memory, then awaited the store, holding no lock. It ran while
`local_unregister` was suspended in its locked `delete_node`, and with a store whose
writes yield its row landed after the delete: the store kept a credential for a node
that no longer exists. A failed save also left the new token in memory with the old
one on disk. It now takes the registry lock and writes the store first.

The shipped SQLiteStore never yields (its calls are synchronous, see its module
docstring), so with it the interleaving cannot happen; the fake store here yields as
any offloading store would. A token set AFTER an unregister has finished is still
recorded -- callers set tokens for ids before registering them -- and an orphan row
is dropped by `load` on restart (M-75719f32c0).
"""

from __future__ import annotations

import asyncio

import pytest

from scheduler.models.node import GPUInfo, Node
from scheduler.registry.node_registry import NodeRegistry

NODE_ID = "node-token-race"


def _node() -> Node:
    return Node(
        node_id=NODE_ID,
        hostname="host",
        ip_address="127.0.0.1",
        region="local",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=8,
        ram_total_gb=32.0,
        available_models=["llama3"],
    )


class _Store:
    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}
        self.tokens: dict[str, str] = {}
        self.delete_entered = asyncio.Event()
        self.delete_may_finish = asyncio.Event()
        self.fail_token_save = False

    async def save_node(self, node: Node) -> None:
        self.nodes[node.node_id] = node

    async def delete_node(self, node_id: str) -> None:
        self.delete_entered.set()
        await self.delete_may_finish.wait()
        self.nodes.pop(node_id, None)
        self.tokens.pop(node_id, None)

    async def save_node_token(self, node_id: str, token: str | None) -> None:
        # Yields, as any store that offloads its I/O does: sqlite_store.py names
        # offloading as the first change if the fleet grows.
        await asyncio.sleep(0)
        if self.fail_token_save:
            raise OSError("database is locked")
        if token:
            self.tokens[node_id] = token
        else:
            self.tokens.pop(node_id, None)


@pytest.mark.asyncio
async def test_a_token_written_during_unregister_leaves_no_orphan() -> None:
    store = _Store()
    registry = NodeRegistry(store=store)  # type: ignore[arg-type]
    await registry.register(_node())

    # The setter is inside its store write when the unregister's delete completes.
    setter = asyncio.create_task(registry.set_node_token(NODE_ID, "late-token"))
    unregister = asyncio.create_task(registry.unregister(NODE_ID))
    store.delete_may_finish.set()
    await asyncio.gather(unregister, setter)

    assert NODE_ID not in store.nodes
    assert NODE_ID not in store.tokens, "a credential row outlived its node in the store"
    assert registry.get_node_token(NODE_ID) is None


@pytest.mark.asyncio
async def test_a_failed_token_save_leaves_memory_unchanged() -> None:
    store = _Store()
    registry = NodeRegistry(store=store)  # type: ignore[arg-type]
    await registry.register(_node())
    await registry.set_node_token(NODE_ID, "first")

    store.fail_token_save = True
    with pytest.raises(OSError, match="locked"):
        await registry.set_node_token(NODE_ID, "second")

    assert registry.get_node_token(NODE_ID) == "first"
    assert store.tokens[NODE_ID] == "first"


@pytest.mark.asyncio
async def test_a_registered_node_still_gets_its_token() -> None:
    store = _Store()
    registry = NodeRegistry(store=store)  # type: ignore[arg-type]
    await registry.register(_node())
    await registry.set_node_token(NODE_ID, "tok")
    assert registry.get_node_token(NODE_ID) == "tok"
    assert store.tokens[NODE_ID] == "tok"
