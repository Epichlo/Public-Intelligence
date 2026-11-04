"""Host probes spawn a resolved executable, with a list argv, no shell, and a timeout.

Bandit B607/B605 on `core/apple_silicon.py` and `core/telemetry.py` (audit findings
T-b078a0a901, T-9b0ccb9495, T-42b0c3d1a9, T-2332afa428): `sysctl` and `vm_stat` were
found through whatever PATH the node inherited, `vm_stat` ran through a shell
(`subprocess.getoutput`), and no call had a timeout, so a hung probe blocked the
caller forever. `core/hardware.py` already resolves `ioreg` with `shutil.which` and
passes `timeout=5`; these now do the same.

Bandit B110 (T-83d484212e, T-a1820baeae, T-0bdfd7867b): three probes swallowed every
exception with `except Exception: pass`, so a broken probe and a machine without the
hardware looked identical. They still fall back, but now say why in the log.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from typing import Any

import pytest

from node.clients.ollama import OllamaClient
from node.core import apple_silicon, telemetry
from node.core.configuration import Settings
from node.telemetry import collector as collector_mod

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                    18945.
Pages speculative:                              1055.
"""


class _Recorder:
    def __init__(self, outputs: dict[str, str]) -> None:
        self.calls: list[tuple[Any, dict[str, Any]]] = []
        self.refused: list[Any] = []
        self._outputs = outputs

    def run(self, argv: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((argv, kwargs))
        name = os.path.basename(argv[0]) if isinstance(argv, list) else str(argv)
        key = name if name in self._outputs else str(argv[-1])
        return subprocess.CompletedProcess(argv, 0, stdout=self._outputs.get(key, ""), stderr="")

    def refuse(self, *args: Any, **_kwargs: Any) -> Any:
        # Recorded, not only raised: the probe's own `except` would swallow the
        # raise and the test would see a fallback value instead of the cause.
        self.refused.append(args)
        raise AssertionError("a probe must not use a shell or an unbounded call")


def _which(name: str) -> str:
    return f"/usr/bin/{name}"


def _assert_safe(rec: _Recorder) -> None:
    assert not rec.refused, f"probe used a shell / unbounded call: {rec.refused!r}"
    assert rec.calls, "no subprocess was spawned through subprocess.run"
    for argv, kwargs in rec.calls:
        assert isinstance(argv, list), argv
        assert os.path.isabs(argv[0]), f"partial executable path: {argv[0]!r}"
        assert not kwargs.get("shell"), argv
        assert kwargs.get("timeout"), f"no timeout on {argv!r}"


def test_apple_silicon_probe_uses_resolved_sysctl_with_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _Recorder({"machdep.cpu.brand_string": "Apple M2", "hw.memsize": str(16 * 1024**3)})
    monkeypatch.setattr(apple_silicon.sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", _which)
    monkeypatch.setattr(apple_silicon.subprocess, "run", rec.run)

    result = apple_silicon.detect_apple_silicon_hardware()

    _assert_safe(rec)
    assert result["unified_memory_gb"] == 16.0


def test_macos_ram_probe_uses_resolved_executables_and_no_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    total = 64 * 1024**3
    rec = _Recorder({"hw.memsize": str(total), "vm_stat": VM_STAT})
    monkeypatch.setattr(telemetry.sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", _which)
    monkeypatch.setattr(telemetry.subprocess, "run", rec.run)
    monkeypatch.setattr(telemetry.subprocess, "getoutput", rec.refuse)
    monkeypatch.setattr(telemetry.subprocess, "check_output", rec.refuse)

    ram = telemetry.get_ram_usage_bytes()

    _assert_safe(rec)
    assert ram == total - (18945 + 1055) * 16384


def test_a_missing_probe_binary_falls_back_without_spawning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _Recorder({})
    monkeypatch.setattr(apple_silicon.sys, "platform", "darwin")
    monkeypatch.setattr(telemetry.sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr(subprocess, "run", rec.run)

    assert apple_silicon.detect_apple_silicon_hardware()["is_apple_silicon"] is False
    assert telemetry.get_ram_usage_bytes() == 8 * 1024**3
    assert rec.calls == []


def test_a_hung_apple_silicon_probe_is_logged_not_swallowed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def hang(argv: Any, **_kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(argv, 5)

    monkeypatch.setattr(apple_silicon.sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", _which)
    monkeypatch.setattr(apple_silicon.subprocess, "run", hang)

    with caplog.at_level(logging.DEBUG):
        result = apple_silicon.detect_apple_silicon_hardware()

    assert result["unified_memory_gb"] == 0.0
    assert any("sysctl" in r.getMessage() for r in caplog.records), caplog.records


@pytest.mark.asyncio
async def test_a_failing_ollama_show_is_logged_not_swallowed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _Broken:
        async def show(self, _name: str) -> Any:
            raise ConnectionError("ollama went away")

    client = OllamaClient(Settings(), client=_Broken())  # type: ignore[arg-type]

    with caplog.at_level(logging.DEBUG):
        assert await client._resolve_context_length("m", "sha256:x") == 2048

    assert any("ollama went away" in r.getMessage() for r in caplog.records), caplog.records


@pytest.mark.asyncio
async def test_a_failing_nvidia_smi_is_logged_not_swallowed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def boom(*_a: Any, **_k: Any) -> Any:
        raise PermissionError("nvidia-smi not executable")

    monkeypatch.setattr(collector_mod.shutil, "which", lambda _n: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(collector_mod.asyncio, "create_subprocess_exec", boom)

    with caplog.at_level(logging.DEBUG):
        gpu = await collector_mod.TelemetryCollector().collect_gpu_metrics()

    assert gpu["name"] == "N/A"
    assert any("nvidia-smi not executable" in r.getMessage() for r in caplog.records)


def test_a_failing_macos_ram_probe_falls_back_rather_than_parsing_its_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # vm_stat exiting non-zero with no output must not read as "0 pages free": that
    # would report every byte of RAM as used. `check=True` is what turns the exit
    # status into the fallback; this models subprocess.run's own handling of it.
    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        ok = os.path.basename(argv[0]) == "sysctl"
        proc = subprocess.CompletedProcess(
            argv, 0 if ok else 1, stdout=str(64 * 1024**3) if ok else "", stderr=""
        )
        if kwargs.get("check"):
            proc.check_returncode()
        return proc

    monkeypatch.setattr(telemetry.sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", _which)
    monkeypatch.setattr(telemetry.subprocess, "run", run)

    assert telemetry.get_ram_usage_bytes() == 8 * 1024**3
