"""Every node sees every canary, and an honest sentence is not an echo.

- M-6b469ad11d: one canary cursor advanced in step with the node cursor, so with a
  fleet size sharing a factor with len(CANARIES) each node only ever saw a fixed
  subset -- with four nodes, one prompt each, which a host can learn and special-case.
- M-f541d0bdd1: "The capital of France is Paris." reuses five of the prompt's words
  in six, crossed the 0.8 overlap bar, and was failed as an echo.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import pytest

from scheduler.core.canary import CANARIES, CanaryProber, CanaryVerifier, looks_like_an_echo
from scheduler.core.config import Settings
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
        available_models=["llama3"],
    )


@pytest.mark.asyncio
async def test_each_node_is_asked_every_canary(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = NodeRegistry()
    for i in range(4):
        await registry.register(_node(f"n{i}"))
    asked: dict[str, set[str]] = defaultdict(set)

    async def fake_infer(**kwargs: Any) -> dict[str, str]:
        asked[kwargs["node_id"]].add(kwargs["prompt"])
        return {"model": kwargs["model"], "response": "unknown"}

    monkeypatch.setattr("scheduler.core.canary.infer_once", fake_infer)
    prober = CanaryProber(
        registry,
        CanaryVerifier(failures_before_quarantine=1000),
        settings=Settings(network_auth_token="t"),
        mesh_client=None,
        interval=3600.0,
    )
    for _ in range(4 * len(CANARIES)):
        await prober.check_one_node()

    every = {c.prompt for c in CANARIES}
    assert all(asked[f"n{i}"] == every for i in range(4)), {k: len(v) for k, v in asked.items()}


@pytest.mark.asyncio
async def test_every_model_is_asked_every_canary(monkeypatch: pytest.MonkeyPatch) -> None:
    """The canary and model cursors advanced together, so with four models and four
    canaries model i was only ever asked canary i -- a host could fake the other
    models on the one prompt each of them is ever sent."""
    registry = NodeRegistry()
    node = _node("n0")
    node.available_models = ["m0", "m1", "m2", "m3"]
    await registry.register(node)
    asked: dict[str, set[str]] = defaultdict(set)

    async def fake_infer(**kwargs: Any) -> dict[str, str]:
        asked[kwargs["model"]].add(kwargs["prompt"])
        return {"model": kwargs["model"], "response": "unknown"}

    monkeypatch.setattr("scheduler.core.canary.infer_once", fake_infer)
    prober = CanaryProber(
        registry,
        CanaryVerifier(failures_before_quarantine=1000),
        settings=Settings(network_auth_token="t"),
        mesh_client=None,
        interval=3600.0,
    )
    for _ in range(len(node.available_models) * len(CANARIES)):
        await prober.check_one_node()

    every = {c.prompt for c in CANARIES}
    assert all(asked[m] == every for m in node.available_models), {
        k: len(v) for k, v in asked.items()
    }


def test_an_honest_sentence_is_not_an_echo() -> None:
    prompt = CANARIES[0].prompt  # What is the capital of France? Answer with one word.
    assert not looks_like_an_echo(prompt, "The capital of France is Paris.")
    assert looks_like_an_echo(prompt, prompt)
    assert looks_like_an_echo(prompt, "What is the capital of France?")
