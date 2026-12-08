"""Integration tests for the Raft-based consensus state replication."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock

import pytest
import zenoh
from scheduler.models.node import GPUInfo, Node
from scheduler.registry.node_registry import NodeRegistry

from experimental.scheduler.consensus import RaftConsensusEngine


@pytest.fixture()
def test_node() -> Node:
    """Fixture providing a mock Node."""
    return Node(
        node_id="test-node-consensus",
        hostname="test-host",
        ip_address="127.0.0.1",
        region="local",
        gpu=GPUInfo(name="unknown", vram_total_gb=16.0, vram_available_gb=16.0),
        cpu_cores=4,
        ram_total_gb=16.0,
        available_models=["llama2"],
    )


@pytest.fixture()
def test_node_partition() -> Node:
    """Fixture providing a second mock Node for partition testing."""
    return Node(
        node_id="partition-node-consensus",
        hostname="partition-host",
        ip_address="127.0.0.1",
        region="local",
        gpu=GPUInfo(name="unknown", vram_total_gb=16.0, vram_available_gb=16.0),
        cpu_cores=4,
        ram_total_gb=16.0,
        available_models=["llama2"],
    )


async def _until(check: Callable[[], Awaitable[bool]], timeout: float, what: str) -> None:
    """Poll `check` until it holds; fail naming `what` after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while not await check():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.05)


async def _sole_leader(engines: list[RaftConsensusEngine], timeout: float) -> RaftConsensusEngine:
    found: list[RaftConsensusEngine] = []

    async def exactly_one() -> bool:
        found[:] = [e for e in engines if e.state == "LEADER"]
        return len(found) == 1

    await _until(exactly_one, timeout, "exactly one leader")
    return found[0]


async def _registered_everywhere(registries: list[NodeRegistry], node_id: str) -> bool:
    return all([await r.exists(node_id) for r in registries])


@pytest.mark.asyncio
async def test_consensus_leader_election_and_replication(
    test_node: Node, test_node_partition: Node
) -> None:
    """Election, replication, failover of the LEADER, and refusal without quorum.

    The old version stopped sched-3 whatever its role and accepted whichever engine
    was already leader, so unless sched-3 led no failover happened (M-0ecb4acca9). It
    waited fixed 0.5 s sleeps for replication (M-933cdb0bda), accepted any
    RuntimeError for quorum loss, including a follower's "no leader" (M-3da2ebb4a9),
    and never checked that the refused entry stayed unapplied (M-eae49d1a6a).
    """
    registries = {name: NodeRegistry() for name in ("sched-1", "sched-2", "sched-3")}
    # Default Zenoh config: peer mode with multicast scouting on, which is how the
    # three in-process engines find each other. (Corrected 2026-11-25, M-88322a5716:
    # this said the config connected locally without scouting; it never did.)
    config = zenoh.Config()
    # Named, not zenoh's default tcp/[::]:0, which an IPv6-less host cannot bind (D23).
    config.insert_json5("listen/endpoints", '["tcp/127.0.0.1:0"]')
    engines = [RaftConsensusEngine(name, r, config) for name, r in registries.items()]
    for engine in engines:
        await engine.start()

    try:
        leader = await _sole_leader(engines, 5.0)
        await leader.propose("register", test_node.model_dump())
        await _until(
            lambda: _registered_everywhere(list(registries.values()), test_node.node_id),
            5.0,
            "replication to all three registries",
        )

        # Failover: stop the leader, whichever engine it is, so an election must run.
        old_term = leader.current_term
        await leader.stop()
        survivors = [e for e in engines if e is not leader]
        new_leader = await _sole_leader(survivors, 10.0)
        assert new_leader.current_term > old_term, "no new election was held"

        await new_leader.propose("register", test_node_partition.model_dump())
        await _until(
            lambda: _registered_everywhere(
                [registries[e.scheduler_id] for e in survivors], test_node_partition.node_id
            ),
            5.0,
            "replication to both survivors",
        )

        # Quorum loss: stop the follower, so the leader alone is one of three.
        # Proposed at once: this engine prunes a peer 5 s after it was last seen,
        # after which a lone survivor counts as its own majority (cut from v1).
        follower = next(e for e in survivors if e is not new_leader)
        await follower.stop()
        assert new_leader.state == "LEADER"
        failed_node = Node(
            node_id="failed-node-consensus",
            hostname="failed-host",
            ip_address="127.0.0.1",
            region="local",
            gpu=GPUInfo(name="unknown", vram_total_gb=16.0, vram_available_gb=16.0),
            cpu_cores=4,
            ram_total_gb=16.0,
            available_models=["llama2"],
        )

        with pytest.raises(TimeoutError, match="Proposal replication timed out"):
            await new_leader.propose("register", failed_node.model_dump())
        assert not await registries[new_leader.scheduler_id].exists(failed_node.node_id), (
            "an entry refused for want of quorum was applied anyway"
        )

    finally:
        for engine in engines:
            await engine.stop()


@pytest.mark.asyncio
async def test_single_node_proposal_is_applied_to_registry(test_node: Node) -> None:
    """A no-peer cluster must apply its own proposals -- it is its own majority.

    Regression guard. `propose` only set `event_to_wait` when peers existed, while
    the immediate-commit branch required `required_quorum <= 1`, which is only true
    when peers is empty. The two conditions were mutually exclusive, so the apply
    call was unreachable: entries were appended to the log and never applied, and
    both `register` and `unregister_node` route through this path.

    This stranded every state change on a single-instance deployment while the
    caller saw success. It surfaced only on Windows CI, where the consensus engine
    could bind an already-listening port and so became active where POSIX fell
    back to direct local mutation -- the platform merely selected the branch.
    """
    registry = NodeRegistry()
    engine = RaftConsensusEngine("scheduler-single", registry)

    # Simulate a live single-instance deployment: active, elected, and peerless.
    engine._is_active = True
    engine.peers = set()
    engine._send_heartbeats = AsyncMock()

    # Proposed DIRECTLY on the engine rather than through `registry.register`.
    #
    # The registry used to route its writes through `consensus_engine.propose` when
    # one was attached, and this test drove that seam. ROADMAP C2 removed the
    # integration -- the engine's only inbound channel was an unauthenticated
    # wildcard Zenoh subscriber that could evict and inject nodes -- so the registry
    # now always mutates locally and there is no seam left to drive.
    #
    # The bug this guards is the engine's own, and is still worth guarding while the
    # module is kept for a possible v2: `propose` only set `event_to_wait` when peers
    # existed, while the immediate-commit branch required `required_quorum <= 1`,
    # true only when peers is EMPTY. The two were mutually exclusive, so the apply
    # call was unreachable and entries were appended and never applied.
    await engine.propose("register", test_node.model_dump())
    assert await registry.exists(test_node.node_id) is True, (
        "the proposal was appended to the log and never applied"
    )
    assert engine.commit_index == 0, "commit index did not advance past the append"

    await engine.propose("unregister_node", {"node_id": test_node.node_id})
    assert await registry.exists(test_node.node_id) is False, (
        "the unregister proposal was appended to the log and never applied"
    )
    assert engine.commit_index == 1, "commit index did not advance past the append"
