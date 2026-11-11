"""The launcher signals only its own daemon, never whatever now holds the PID.

`node.pid` outlives its process. Once the OS reuses the number, `is_running` saw a
live PID and called it the node (M-2588cde215), and `stop` sent SIGTERM, then
SIGKILL, to an unrelated process (M-cfded2f215). Run for real against a copy of the
script in a scratch tree, so no real pid file is touched.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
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


def test_stop_still_stops_the_node(tmp_path: Path) -> None:
    """The guard must not make the launcher unable to stop its own daemon."""
    root = _tree(tmp_path)
    node = _spawn("-m", "node.main", "--port", "0")
    try:
        (root / "packages" / "node" / "node.pid").write_text(f"{node.pid}\n")
        # Reap it as soon as it dies: an unreaped child is a zombie, which `kill -0`
        # still sees, and the launcher would wait its full 10 s and SIGKILL.
        reaper = threading.Thread(target=node.wait, daemon=True)
        reaper.start()
        result = _launcher(root, "stop")
        reaper.join(timeout=15)
        assert node.poll() is not None, result.stdout
        assert "stopped" in result.stdout
    finally:
        if node.poll() is None:
            node.kill()
            node.wait()
