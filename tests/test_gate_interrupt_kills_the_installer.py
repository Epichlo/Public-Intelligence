"""Interrupting the gate also stops the installer it started.

`with_deadline` in `scripts/verify.sh` starts the installer under `set -m`, so the
installer gets a process group of its own and the deadline can kill it whole. The
same thing kept it out of the terminal's foreground group: Ctrl-C, which the terminal
sends to that group, stopped the gate and left the installer, and its pip, running
with nobody waiting for it. `with_deadline` now traps INT and TERM, kills the
installer's group, and then dies of the same signal, so the gate stops as it did.

Driven like a terminal or a job runner would: the gate runs in its own session and
the signal goes to the gate's process group. Harness: tests/test_gate_installer_deadline.py.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from posix_shell import bash
from test_gate_installer_deadline import _alive, _executable, _hanging, _tree

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash script")


def _wait_for(path: Path, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8").strip():
            return True
        time.sleep(0.1)
    return False


def _gone(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM], ids=["INT", "TERM"])
@pytest.mark.parametrize(
    "script", ["install.sh", "scripts/verify_install.sh"], ids=["dry-run", "real-install"]
)
def test_interrupting_the_gate_kills_the_installer(
    tmp_path: Path, script: str, sig: signal.Signals
) -> None:
    # pytestmark already skips this on Windows. This branch says the same to mypy,
    # which checks the file as win32 too: os.killpg and SIGKILL are POSIX-only (D23).
    if sys.platform == "win32":
        pytest.skip("process groups are POSIX-only")
    root = _tree(tmp_path)
    child_pid = tmp_path / "state" / "child.pid"
    _executable(root / script, _hanging(child_pid))
    base = {k: v for k, v in os.environ.items() if not k.startswith("VERIFY_")}
    gate = subprocess.Popen(
        [bash(), str(root / "scripts" / "verify.sh")],
        env={
            **base,
            "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "FAKE_STATE": str(tmp_path / "state"),
            # Far beyond this test: only the interrupt may end the installer.
            "VERIFY_INSTALL_DEADLINE": "600",
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    pid = 0
    try:
        assert _wait_for(child_pid, 60), "the installer never started"
        pid = int(child_pid.read_text(encoding="utf-8"))
        os.killpg(gate.pid, sig)
        assert gate.wait(timeout=30) != 0, "an interrupted gate must not exit 0"
        assert _gone(pid, 10), "the installer's child outlived the interrupted gate"
    finally:
        if gate.poll() is None:
            os.killpg(gate.pid, signal.SIGKILL)
        if pid and _alive(pid):
            os.kill(pid, signal.SIGKILL)
