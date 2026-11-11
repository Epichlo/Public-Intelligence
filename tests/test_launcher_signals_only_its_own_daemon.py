"""The launcher signals only its own daemon, never whatever now holds the PID.

`node.pid` outlives its process. Once the OS reuses the number, `is_running` saw a
live PID and called it the node (M-2588cde215), and `stop` sent SIGTERM, then
SIGKILL, to an unrelated process (M-cfded2f215). Run for real against a copy of the
script in a scratch tree, so no real pid file is touched.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash launcher")


def _tree(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "packages" / "node").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "scripts" / "launch_host_node.sh", tmp_path / "scripts")
    return tmp_path


def _launcher(root: Path, action: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(root / "scripts" / "launch_host_node.sh"), action],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _spawn(*argv: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", *argv])


def test_stop_leaves_a_stranger_holding_the_pid_alone(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    stranger = _spawn("not-the-node")
    try:
        (root / "packages" / "node" / "node.pid").write_text(f"{stranger.pid}\n")
        result = _launcher(root, "stop")
        time.sleep(0.2)
        assert stranger.poll() is None, f"stop killed an unrelated process: {result.stdout}"
        assert "not running" in result.stdout
        assert not (root / "packages" / "node" / "node.pid").exists()
    finally:
        stranger.kill()
        stranger.wait()


def test_status_does_not_call_a_stranger_the_node(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    stranger = _spawn("not-the-node")
    try:
        (root / "packages" / "node" / "node.pid").write_text(f"{stranger.pid}\n")
        assert "RUNNING" not in _launcher(root, "status").stdout
    finally:
        stranger.kill()
        stranger.wait()


def _fake_node(root: Path, body: str) -> None:
    """Install a stand-in for the node CLI where the launcher looks for it."""
    cli = root / "packages" / "node" / ".venv" / "bin" / "public-intelligence-node"
    cli.parent.mkdir(parents=True)
    cli.write_text(f"#!{sys.executable}\n{body}")
    cli.chmod(0o755)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _kill(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)


def test_stop_still_stops_the_node(tmp_path: Path) -> None:
    """The guard must not make the launcher unable to stop its own daemon."""
    root = _tree(tmp_path)
    _fake_node(root, "import time\ntime.sleep(60)\n")
    started = _launcher(root, "start")
    assert "started successfully" in started.stdout, started.stdout + started.stderr
    pid = int((root / "packages" / "node" / "node.pid").read_text().split()[0])
    try:
        assert "RUNNING" in _launcher(root, "status").stdout
        result = _launcher(root, "stop")
        time.sleep(0.2)
        assert not _alive(pid), result.stdout
        assert "stopped" in result.stdout
    finally:
        _kill(pid)


def test_a_stranger_whose_command_mentions_the_node_is_not_the_node(tmp_path: Path) -> None:
    """The identity check was a substring match: any command line containing
    `node.main` -- `grep node.main`, an editor on node/main.py -- passed for the node."""
    root = _tree(tmp_path)
    stranger = _spawn("-m", "node.main", "--port", "0")
    try:
        (root / "packages" / "node" / "node.pid").write_text(f"{stranger.pid}\n")
        assert "RUNNING" not in _launcher(root, "status").stdout
        _launcher(root, "stop")
        time.sleep(0.2)
        assert stranger.poll() is None, "stop signalled a stranger that merely named node.main"
    finally:
        stranger.kill()
        stranger.wait()


def test_sigkill_is_not_sent_once_the_pid_is_no_longer_the_node(tmp_path: Path) -> None:
    """After the 10 s wait, SIGKILL went to the PID without asking who holds it now.
    Here the node answers SIGTERM by exec'ing into something else -- same PID, new
    identity, exactly what PID reuse looks like from outside."""
    root = _tree(tmp_path)
    _fake_node(
        root,
        "import os, signal, time\n"
        "signal.signal(signal.SIGTERM, lambda *_: os.execv('/bin/sleep', ['sleep', '30']))\n"
        "time.sleep(60)\n",
    )
    started = _launcher(root, "start")
    assert "started successfully" in started.stdout, started.stdout + started.stderr
    pid = int((root / "packages" / "node" / "node.pid").read_text().split()[0])
    try:
        result = _launcher(root, "stop")
        assert _alive(pid), (
            f"SIGKILL reached a process that was no longer the node: {result.stdout}"
        )
        assert "SIGKILL" not in result.stdout.replace("Not sending SIGKILL", "")
    finally:
        _kill(pid)
