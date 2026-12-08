"""The gate's installer steps have a deadline: a hung install FAILS, it never stalls.

`scripts/verify.sh` ran `install.sh --dry-run` and `scripts/verify_install.sh` with
no bound. A hung `pip install --upgrade pip setuptools wheel` was seen stalling the
gate for about 16 minutes, and it could stall it forever with no receipt written
(audit finding M-262c7c1bf6). Both steps now run under `with_deadline
"$VERIFY_INSTALL_DEADLINE"` (default 1800s); on the deadline the whole process group
is killed -- pip is the installer's child, not the step itself -- and the step is FAIL.

The mechanism and the variable name came from
`claude/autonomous-architecture-decision-sqtiuy`; since the merge there is one copy,
and the tests this file duplicated are kept only in that branch's
`tests/test_verify_gate_records_what_it_ran.py` (docs/MERGE_NOTES.md). The harness is the audit branch's: the byte-identical gate
runs in a temporary tree whose `.venv/bin/python` is a stub where every check passes.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from posix_shell import bash

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash script")

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "verify.sh"
STEP = "install.sh (real, throwaway copy)"
DRY_RUN = "install.sh --dry-run"

CLEAN = "a" * 40 + " " + "f" * 64 + " false\n"

STUB_PYTHON = r"""#!/usr/bin/env bash
case "${1:-}" in
    -V) echo "Python 3.13.0"; exit 0 ;;
    -c) echo "3.13"; exit 0 ;;
esac
case "$*" in
    *state_fingerprint.py*) cat "$FAKE_STATE/receipt"; exit 0 ;;
esac
exit 0
"""


def _executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, root / "scripts" / "verify.sh")
    _executable(root / ".venv" / "bin" / "python", STUB_PYTHON)
    _executable(root / ".venv" / "bin" / "shellcheck", "#!/bin/sh\nexit 0\n")
    _executable(root / "install.sh", "#!/bin/sh\nexit 0\n")
    _executable(root / "scripts" / "verify_install.sh", "#!/bin/sh\nexit 0\n")
    state = tmp_path / "state"
    state.mkdir()
    (state / "receipt").write_text(CLEAN, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    # Other CI interpreters a runner may have on PATH: compiling the fake tree's
    # missing package dirs would fail, which is not what these tests are about.
    for name in ("python3.11", "python3.12", "python3.14"):
        _executable(bin_dir / name, "#!/bin/sh\nexit 0\n")
    # ...and the suites the gate runs under the older ones, in their cached venvs
    # (the audit branch's step, merged in; same stubs as its harness).
    _executable(root / "scripts" / "compat_venv.sh", "#!/bin/sh\nexit 0\n")
    for name in ("python3.11", "python3.12"):
        _executable(root / ".venv" / "compat" / name / "bin" / "python", "#!/bin/sh\nexit 0\n")
    return root


def _gate(
    root: Path, *args: str, env: dict[str, str] | None = None, timeout: float = 60
) -> subprocess.CompletedProcess[str]:
    tmp = root.parent
    base = {k: v for k, v in os.environ.items() if not k.startswith("VERIFY_")}
    return subprocess.run(
        [bash(), str(root / "scripts" / "verify.sh"), *args],
        env={
            **base,
            "PATH": f"{tmp / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "FAKE_STATE": str(tmp / "state"),
            **(env or {}),
        },
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _bundle(root: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (root / "zones" / "verified" / "latest.verified.json").read_text(encoding="utf-8")
    )
    return data


def _steps(bundle: dict[str, Any]) -> dict[str, str]:
    return {step["step"]: step["result"] for step in bundle["steps"]}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie still answers kill(0); ps says whether it has exited.
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


def _hanging(child_pid: Path) -> str:
    # A grandchild too: a stalled pip is a child of the installer, not the step itself.
    return f'#!/usr/bin/env bash\nsleep 120 &\necho $! > "{child_pid}"\nwait\n'


def test_the_harness_passes_when_every_stub_passes(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    result = _gate(root)
    assert result.returncode == 0, result.stdout + result.stderr
    bundle = _bundle(root)
    assert bundle["verdict"] == "pass"
    assert _steps(bundle)[STEP] == "pass"
    assert _steps(bundle)[DRY_RUN] == "pass"


# The real-install case and the bad-deadline test lived here too; after the merge
# they are the audit branch's copies in tests/test_verify_gate_records_what_it_ran.py
# (docs/MERGE_NOTES.md). The dry-run case is only here.
@pytest.mark.parametrize(("script", "step"), [("install.sh", DRY_RUN)], ids=["dry-run"])
def test_a_stalled_installer_run_is_killed_and_fails(
    tmp_path: Path, script: str, step: str
) -> None:
    root = _tree(tmp_path)
    child_pid = tmp_path / "state" / "child.pid"
    _executable(root / script, _hanging(child_pid))
    started = time.monotonic()
    alive = False
    try:
        result = _gate(root, env={"VERIFY_INSTALL_DEADLINE": "2"}, timeout=60)
    finally:
        if child_pid.exists():
            pid = int(child_pid.read_text(encoding="utf-8"))
            alive = _alive(pid)
            if alive:
                os.kill(pid, signal.SIGKILL)
    assert time.monotonic() - started < 45
    assert result.returncode == 1, result.stdout
    # A receipt is still written, and it says FAIL.
    bundle = _bundle(root)
    assert bundle["verdict"] == "FAIL"
    assert _steps(bundle)[step] == "FAIL"
    assert "timed out after 2s" in result.stdout + result.stderr
    assert not alive, "the stalled installer's child outlived the gate"


def test_a_timed_out_install_says_so_and_does_not_blame_the_network(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    child_pid = tmp_path / "state" / "child.pid"
    _executable(root / "scripts" / "verify_install.sh", _hanging(child_pid))
    try:
        result = _gate(root, env={"VERIFY_INSTALL_DEADLINE": "2"}, timeout=60)
    finally:
        if child_pid.exists():
            pid = int(child_pid.read_text(encoding="utf-8"))
            if _alive(pid):
                os.kill(pid, signal.SIGKILL)
    out = result.stdout + result.stderr
    assert "the installer step timed out after 2s (VERIFY_INSTALL_DEADLINE)" in out
    assert "pip appeared unable to reach a package index" not in out
