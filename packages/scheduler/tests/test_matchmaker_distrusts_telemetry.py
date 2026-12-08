"""Self-reported telemetry must not let a node buy its way to the top of matchmaking.

score = reliability*100 - queue*15 - cpu*0.5 used values the node reports about
itself, unclamped, so reliability_score=1e9 or a negative queue won every match and
NaN scrambled the sort (audit findings M-b90c86c8c8, M-e5f9e2cb42, M-7843271b54).
"""

import math

import pytest

from scheduler.core.matchmaker import CapabilityMatchmaker
from scheduler.registry.node_registry import NodeRegistry
from tests.factories import make_node

HONEST = {"reliability_score": 1.0, "queue_depth": 0, "cpu_utilization": 10.0}


@pytest.mark.parametrize(
    "lie",
    [
        {"reliability_score": 1e9},
        {"reliability_score": math.inf},
        {"reliability_score": math.nan},
        {"queue_depth": -1_000_000},
        {"cpu_utilization": -1e6},
        {"queue_depth": math.nan},
    ],
)
@pytest.mark.anyio
async def test_a_lying_busier_node_does_not_outrank_an_honest_idle_one(
    lie: dict[str, float],
) -> None:
    registry = NodeRegistry()
    await registry.register(make_node("honest"))
    await registry.register(make_node("liar"))
    registry._telemetry["honest"] = dict(HONEST)
    # Busier on TWO axes, so a lie about one cannot erase it. Clamping cannot detect
    # a node claiming to be idle -- it bounds the damage of a lie to "as good as an
    # honest idle node", never better.
    registry._telemetry["liar"] = {**HONEST, "cpu_utilization": 90.0, "queue_depth": 1, **lie}

    honest, liar = await registry.get("honest"), await registry.get("liar")
    assert honest is not None and liar is not None
    nodes = [honest, liar]
    ranked = CapabilityMatchmaker(registry).score_nodes({}, nodes)
    assert ranked[0][0].node_id == "honest", ranked
    assert all(math.isfinite(score) for _, score in ranked)
