"""Canary quarantine must not be escapable by passing occasionally (decision D1).

- One passing reply released a quarantined node, so a host that answers "4" to
  everything -- right for one canary in four -- was released every cycle and
  served between re-quarantines (audit finding M-9386c07cc4).
- The prober only ever asked about the node's first listed model, so a host
  could run a real model for that one and fake the rest (M-9523f404d9).
"""

from __future__ import annotations

from typing import Any

import pytest

from scheduler.core.canary import CANARIES, CanaryProber, CanaryVerifier
from scheduler.core.config import Settings
from scheduler.main import create_app
from scheduler.models.node import GPUInfo, Node
from scheduler.registry.node_registry import NodeRegistry

CAPITAL = CANARIES[0]


def test_a_host_that_answers_four_to_everything_stays_quarantined() -> None:
    verifier = CanaryVerifier(failures_before_quarantine=3)
    served_after_quarantine = 0
    quarantined_once = False
    for i in range(40):
        verifier.record("n1", CANARIES[i % len(CANARIES)], "4")
        quarantined_once = quarantined_once or verifier.is_quarantined("n1")
        if quarantined_once and not verifier.is_quarantined("n1"):
            served_after_quarantine += 1
    assert quarantined_once
    assert served_after_quarantine == 0


def test_release_needs_a_run_of_passes_not_one() -> None:
    verifier = CanaryVerifier(failures_before_quarantine=3)
    for _ in range(3):
        verifier.record("n1", CAPITAL, "token_556")
    assert verifier.is_quarantined("n1")

    verifier.record("n1", CAPITAL, "Paris")
    verifier.record("n1", CAPITAL, "Paris")
    assert verifier.is_quarantined("n1"), "two passes must not release"
    verifier.record("n1", CAPITAL, "Paris")
    assert not verifier.is_quarantined("n1"), "recovery is still automatic"


async def test_the_prober_asks_about_every_listed_model(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = NodeRegistry()
    await registry.local_register(
        Node(
            node_id="n1",
            hostname="n1.local",
            ip_address="10.0.0.1",
            region="us-east",
            gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
            cpu_cores=8,
            ram_total_gb=32.0,
            available_models=["real-model", "faked-model"],
        )
    )
    asked: list[str] = []

    async def fake_infer(**kwargs: Any) -> dict[str, str]:
        asked.append(kwargs["model"])
        return {"model": kwargs["model"], "response": "Paris"}

    monkeypatch.setattr("scheduler.core.canary.infer_once", fake_infer)
    prober = CanaryProber(
        registry,
        CanaryVerifier(),
        settings=Settings(network_auth_token="t"),
        mesh_client=None,
        interval=3600.0,
    )
    for _ in range(4):
        await prober.check_one_node()
    assert set(asked) == {"real-model", "faked-model"}


def test_the_deployed_app_always_wires_a_canary_verifier() -> None:
    """M-99c6dd3ad6: `canary=None` is fail-open, so the app must never pass None."""
    app = create_app()
    assert isinstance(app.state.canary, CanaryVerifier)
    assert app.state.scheduling_engine.strategy.canary is app.state.canary


async def test_a_departed_node_s_model_cursor_is_pruned(monkeypatch: pytest.MonkeyPatch) -> None:
    """The per-node model cursor must not grow with every node that ever registered."""
    registry = NodeRegistry()
    for node_id in ("stays", "leaves"):
        await registry.local_register(
            Node(
                node_id=node_id,
                hostname=f"{node_id}.local",
                ip_address="10.0.0.1",
                region="us-east",
                gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
                cpu_cores=8,
                ram_total_gb=32.0,
                available_models=["llama3"],
            )
        )

    async def fake_infer(**kwargs: Any) -> dict[str, str]:
        return {"model": kwargs["model"], "response": "Paris"}

    monkeypatch.setattr("scheduler.core.canary.infer_once", fake_infer)
    prober = CanaryProber(
        registry,
        CanaryVerifier(),
        settings=Settings(network_auth_token="t"),
        mesh_client=None,
        interval=3600.0,
    )
    await prober.check_one_node()
    await prober.check_one_node()
    assert set(prober._model_cursor) == {"stays", "leaves"}

    await registry.unregister("leaves")
    await prober.check_one_node()
    assert set(prober._model_cursor) == {"stays"}
