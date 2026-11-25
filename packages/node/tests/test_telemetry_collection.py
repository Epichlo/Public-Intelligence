"""Unit tests for resource telemetry collection.

The `ZenohTelemetryHeartbeat` that used to share this file is gone: it
published plaintext JSON on the telemetry topic, which the Scheduler's
authenticated-mesh-ingress gate silently drops -- a publisher whose every
frame vanished without an error, and whose only observable effect would
have been nodes aging out of the registry. Production telemetry goes
through `node.core.telemetry.TelemetryEmitter`, which seals envelopes.
tests/test_unsigned_telemetry_heartbeat_is_gone.py pins the removal.
"""

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from node.telemetry import collector as collector_module
from node.telemetry.collector import TelemetryCollector


@pytest.mark.anyio
async def test_telemetry_collector_types() -> None:
    """Verify that the collector outputs expected types and ranges."""
    collector = TelemetryCollector()
    metrics = await collector.collect()

    # 1. Assert CPU & Memory type specifications
    assert isinstance(metrics["cpu_utilization"], float)
    assert isinstance(metrics["cpu_cores"], int)
    assert isinstance(metrics["ram_total_bytes"], int)
    assert isinstance(metrics["ram_available_bytes"], int)
    assert isinstance(metrics["ram_used_bytes"], int)
    assert isinstance(metrics["ram_utilization_pct"], float)

    # 2. Assert GPU/VRAM type specifications
    assert isinstance(metrics["gpu_name"], str)
    assert isinstance(metrics["gpu_utilization"], float)
    assert isinstance(metrics["vram_total_bytes"], int)
    assert isinstance(metrics["vram_available_bytes"], int)
    assert isinstance(metrics["vram_used_bytes"], int)

    # 3. Assert value bounds
    assert metrics["cpu_cores"] >= 1
    assert metrics["ram_total_bytes"] > 0
    assert 0.0 <= metrics["ram_utilization_pct"] <= 100.0
    assert 0.0 <= metrics["cpu_utilization"] <= 100.0
    assert 0.0 <= metrics["gpu_utilization"] <= 100.0
    assert metrics["ram_available_bytes"] <= metrics["ram_total_bytes"]
    assert metrics["ram_used_bytes"] <= metrics["ram_total_bytes"]
    for key in ("vram_total_bytes", "vram_available_bytes", "vram_used_bytes"):
        assert metrics[key] >= 0, key
    assert metrics["vram_available_bytes"] <= metrics["vram_total_bytes"]
    assert metrics["vram_used_bytes"] <= metrics["vram_total_bytes"]


@pytest.mark.anyio
async def test_each_field_comes_from_its_own_source() -> None:
    """Every figure is the reading it is named after, not a neighbour's.

    The real-host test above can only bound what this machine reports, and on a host
    with no NVIDIA card every VRAM figure is 0 (M-95f9a4f2c2). Distinct fake readings
    make a swapped or dropped field visible.
    """
    gpu: dict[str, Any] = {
        "name": "Fake GPU",
        "utilization": 41.0,
        "vram_total_bytes": 24_000,
        "vram_available_bytes": 9_000,
        "vram_used_bytes": 15_000,
    }
    memory = SimpleNamespace(total=64_000, available=20_000, used=40_000, percent=62.5)

    async def fake_gpu(self: TelemetryCollector) -> dict[str, Any]:
        return gpu

    with (
        patch.object(collector_module.psutil, "cpu_percent", return_value=17.5),
        patch.object(collector_module.psutil, "cpu_count", return_value=12),
        patch.object(collector_module.psutil, "virtual_memory", return_value=memory),
        patch.object(TelemetryCollector, "collect_gpu_metrics", fake_gpu),
    ):
        metrics = await TelemetryCollector().collect()

    assert metrics == {
        "cpu_utilization": 17.5,
        "cpu_cores": 12,
        "ram_total_bytes": 64_000,
        "ram_available_bytes": 20_000,
        "ram_used_bytes": 40_000,
        "ram_utilization_pct": 62.5,
        "gpu_name": "Fake GPU",
        "gpu_utilization": 41.0,
        "vram_total_bytes": 24_000,
        "vram_available_bytes": 9_000,
        "vram_used_bytes": 15_000,
    }
