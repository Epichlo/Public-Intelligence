"""A hung nvidia-smi must not hang the node.

`collect_gpu_metrics` awaited `process.communicate()` with no bound, and a wedged
driver (or a GPU fallen off the bus) makes nvidia-smi hang indefinitely. Hardware
detection at startup goes through the same call. Audit findings M-6c7cc78c13,
M-0129e48efc.
"""

import asyncio
import stat
import subprocess
import time
from pathlib import Path

import pytest

from node.telemetry import collector as collector_mod
from node.telemetry.collector import TelemetryCollector


@pytest.mark.anyio
async def test_a_hung_nvidia_smi_returns_the_fallback_and_is_killed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = tmp_path / "nvidia-smi"
    # A loop, not `exec sleep`: exec would replace this script's command line, so
    # the leftover check below could never find it and would pass vacuously.
    fake.write_text("#!/bin/sh\nwhile :; do sleep 1; done\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr("node.telemetry.collector.shutil.which", lambda name: str(fake))
    monkeypatch.setattr(collector_mod, "NVIDIA_SMI_TIMEOUT_SECONDS", 0.3)

    started = time.monotonic()
    metrics = await asyncio.wait_for(TelemetryCollector().collect_gpu_metrics(), timeout=5.0)
    assert time.monotonic() - started < 3.0
    assert metrics["name"] == "N/A"

    # Killed and reaped, not orphaned: nothing is still running from the fake path.
    leftover = subprocess.run(["pgrep", "-f", str(fake)], capture_output=True, check=False)
    assert leftover.returncode == 1, leftover.stdout
