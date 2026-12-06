"""Host probes report the hardware that is there, and clean up after themselves.

Audit findings M-b136693ce4 (a cancelled nvidia-smi probe orphaned its child),
M-dca8b20a0d (only the first GPU was read), M-9e2f71eaaf ('[N/A]' utilisation threw
the whole GPU away), M-026874c54a (an unreadable hw.memsize turned an Apple Silicon
host into cpu-only), M-c25676e1e7 / M-6fc38b4587 (the Apple probe's blocking
subprocesses ran on the event loop), M-f5f68b32d2 (the wrong `*context_length` key
could win), M-5a1a314fdf (a streamed 404 surfaced as a generic failure).
"""

import asyncio
import stat
import subprocess
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import ollama
import pytest

from node.clients import OllamaClient, OllamaError
from node.core import apple_silicon
from node.core import hardware as hardware_mod
from node.core.configuration import Settings
from node.models import InferenceRequest
from node.telemetry.collector import TelemetryCollector

MIB = 1024 * 1024


def _fake_nvidia_smi(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, script: str) -> Path:
    fake = tmp_path / "nvidia-smi"
    fake.write_text("#!/bin/sh\n" + script)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr("node.telemetry.collector.shutil.which", lambda name: str(fake))
    return fake


@pytest.mark.anyio
async def test_a_cancelled_probe_kills_and_reaps_nvidia_smi(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _fake_nvidia_smi(monkeypatch, tmp_path, "while :; do sleep 1; done\n")

    task = asyncio.create_task(TelemetryCollector().collect_gpu_metrics())
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    leftover = subprocess.run(["pgrep", "-f", str(fake)], capture_output=True, check=False)
    assert leftover.returncode == 1, leftover.stdout


@pytest.mark.anyio
async def test_every_gpu_is_counted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _fake_nvidia_smi(
        monkeypatch,
        tmp_path,
        "echo 'NVIDIA RTX 4090, 10, 24564, 20000, 4564'\n"
        "echo 'NVIDIA RTX 4090, 30, 24564, 10000, 14564'\n",
    )
    metrics = await TelemetryCollector().collect_gpu_metrics()
    assert metrics["name"] == "NVIDIA RTX 4090"
    assert metrics["vram_total_bytes"] == 2 * 24564 * MIB
    assert metrics["vram_available_bytes"] == 30000 * MIB
    assert metrics["vram_used_bytes"] == (4564 + 14564) * MIB
    assert metrics["utilization"] == 20.0


@pytest.mark.anyio
async def test_unreported_utilisation_keeps_the_card(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_nvidia_smi(monkeypatch, tmp_path, "echo 'Tesla T4, [N/A], 15360, 15000, 360'\n")
    metrics = await TelemetryCollector().collect_gpu_metrics()
    assert metrics["name"] == "Tesla T4"
    assert metrics["vram_total_bytes"] == 15360 * MIB
    assert metrics["utilization"] == 0.0


def test_an_unreadable_memsize_falls_back_to_total_ram(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("node.core.apple_silicon.sys.platform", "darwin")
    monkeypatch.setattr("node.core.apple_silicon.shutil.which", lambda name: "/usr/sbin/sysctl")
    answers = {"machdep.cpu.brand_string": "Apple M2", "hw.memsize": ""}
    monkeypatch.setattr(apple_silicon, "_sysctl", lambda _s, key: answers[key])
    monkeypatch.setattr(
        "node.core.apple_silicon.psutil.virtual_memory", lambda: MagicMock(total=16 * 1024**3)
    )

    profile = apple_silicon.detect_apple_silicon_hardware()

    assert profile["is_apple_silicon"] is True
    assert profile["unified_memory_gb"] == 16.0


class _NoGpu:
    async def collect_gpu_metrics(self) -> dict[str, Any]:
        return {"name": "N/A", "vram_total_bytes": 0}


@pytest.mark.anyio
async def test_the_apple_probe_does_not_run_on_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[threading.Thread] = []

    def _probe() -> None:
        seen.append(threading.current_thread())

    monkeypatch.setattr(hardware_mod, "_detect_apple_silicon", _probe)
    await hardware_mod.detect_gpu(_NoGpu())

    assert seen
    assert seen[0] is not threading.main_thread()


@pytest.mark.anyio
async def test_the_architecture_context_length_wins_over_a_rope_scaling_key() -> None:
    mock_client = AsyncMock()
    show = MagicMock()
    show.modelinfo = {
        "general.architecture": "llama",
        "llama.rope.scaling.original_context_length": 8192,
        "llama.context_length": 131072,
    }
    mock_client.show.return_value = show
    client = OllamaClient(Settings(ollama_host="http://mock:11434"), client=mock_client)

    assert await client._resolve_context_length("m", None) == 131072


@pytest.mark.anyio
async def test_a_streamed_404_says_the_model_was_not_found() -> None:
    async def _missing() -> AsyncIterator[str]:
        raise ollama.ResponseError("model 'nope' not found", status_code=404)
        yield  # pragma: no cover -- makes this an async generator

    mock_client = AsyncMock()
    mock_client.generate.return_value = _missing()
    client = OllamaClient(Settings(ollama_host="http://mock:11434"), client=mock_client)

    with pytest.raises(OllamaError, match="was not found"):
        async for _ in client.generate_stream(InferenceRequest(model="nope", prompt="hi")):
            pass
