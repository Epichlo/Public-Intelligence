"""A hung nvidia-smi must not hang the node.

`collect_gpu_metrics` awaited `process.communicate()` with no bound, and a wedged
driver (or a GPU fallen off the bus) makes nvidia-smi hang indefinitely. Hardware
detection at startup goes through the same call. Audit findings M-6c7cc78c13,
M-0129e48efc.
"""

import asyncio
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from node.telemetry import collector as collector_mod
from node.telemetry.collector import TelemetryCollector

from .conftest import FakeNvidiaSmi


@pytest.mark.anyio
async def test_a_hung_nvidia_smi_returns_the_fallback_and_is_killed(
    monkeypatch: pytest.MonkeyPatch,
    fake_nvidia_smi: FakeNvidiaSmi,
    processes_running: Callable[[Path], list[int]],
) -> None:
    # Hangs in a loop the leftover check can find (see the fixture in conftest.py).
    fake = fake_nvidia_smi(hang=True)
    monkeypatch.setattr(collector_mod, "NVIDIA_SMI_TIMEOUT_SECONDS", 0.3)

    started = time.monotonic()
    metrics = await asyncio.wait_for(TelemetryCollector().collect_gpu_metrics(), timeout=5.0)
    assert time.monotonic() - started < 3.0
    assert metrics["name"] == "N/A"

    # Killed and reaped, not orphaned: nothing is still running from the fake path.
    assert processes_running(fake) == [], "the hung nvidia-smi was left running"
