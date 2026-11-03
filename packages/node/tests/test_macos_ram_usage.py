"""macOS RAM usage must come from vm_stat, not from the fallback constant.

vm_stat's header is "Mach Virtual Memory Statistics: (page size of 16384 bytes)", so
`line.split()[4]` was "(page"; int() raised, and the except branch returned a fixed
8 GiB on every Mac. Audit finding M-c64d243d25.
"""

import shutil
import subprocess
from typing import Any

import pytest

from node.core import telemetry

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                    18945.
Pages active:                                 400000.
Pages speculative:                              1055.
"""


def test_ram_usage_is_computed_from_vm_stat(monkeypatch: pytest.MonkeyPatch) -> None:
    total = 64 * 1024**3
    monkeypatch.setattr(telemetry.sys, "platform", "darwin")

    def run(argv: list[str], **_k: Any) -> subprocess.CompletedProcess[str]:
        out = VM_STAT if argv[0].endswith("vm_stat") else str(total)
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(telemetry.subprocess, "run", run)
    assert telemetry.get_ram_usage_bytes() == total - (18945 + 1055) * 16384
