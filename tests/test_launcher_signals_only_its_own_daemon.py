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
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash launcher")


def _tree(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "packages" / "node").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "scripts" / "launch_host_node.sh", tmp_path / "scripts")
    return tmp_path


def _launcher(root: Path, action: str, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [bash(), str(root / "scripts" / "launch_host_node.sh"), action, *extra],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _spawn(*argv: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", *argv])


def test_stop_leaves_a_stranger_holding_the_pid_alone(tmp_path: Path) -> None:
    """Neither the process nor its pid file: an alive, unverified PID may be a node an
    older launcher started under a command line this one does not recognise, and
    deleting node.pid would leave it running with nothing pointing at it."""
    root = _tree(tmp_path)
    stranger = _spawn("not-the-node")
    try:
        (root / "packages" / "node" / "node.pid").write_text(f"{stranger.pid}\n")
        result = _launcher(root, "stop")
        time.sleep(0.2)
        assert stranger.poll() is None, f"stop killed an unrelated process: {result.stdout}"
        assert (root / "packages" / "node" / "node.pid").exists(), (
            f"stop deleted the pid file of a live, unverified process: {result.stdout}"
        )
        assert "node.pid" in result.stdout and str(stranger.pid) in result.stdout
    finally:
        stranger.kill()
        stranger.wait()


def test_start_does_not_overwrite_the_pid_file_of_a_live_unverified_process(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path)
    _fake_node(root, "import time\ntime.sleep(60)\n")
    stranger = _spawn("not-the-node")
    pid_file = root / "packages" / "node" / "node.pid"
    try:
        pid_file.write_text(f"{stranger.pid}\n")
        result = _launcher(root, "start")
        assert pid_file.read_text().strip() == str(stranger.pid), result.stdout
        assert "started successfully" not in result.stdout
    finally:
        stranger.kill()
        stranger.wait()
        with contextlib.suppress(ValueError, OSError):
            _kill(int(pid_file.read_text().split()[0]))


def _legacy_node(root: Path, form: str) -> subprocess.Popen[bytes]:
    """A node the previous launcher started: same argv, but no node.identity."""
    node_dir = root / "packages" / "node"
    if form == "cli":
        _fake_node(root, "import time\ntime.sleep(60)\n")
        argv = [str(node_dir / ".venv" / "bin" / "public-intelligence-node")]
    else:
        (node_dir / "src" / "node").mkdir(parents=True)
        (node_dir / "src" / "node" / "__init__.py").write_text("")
        (node_dir / "src" / "node" / "main.py").write_text("import time\ntime.sleep(60)\n")
        venv_python = node_dir / ".venv" / "bin" / "python3"
        venv_python.parent.mkdir(parents=True)
        venv_python.symlink_to(sys.executable)
        argv = [str(venv_python), "-m", "node.main"]
    env = {**os.environ, "PYTHONPATH": str(node_dir / "src")}
    proc = subprocess.Popen([*argv, "--host", "0.0.0.0", "--port", "8080"], cwd=node_dir, env=env)
    time.sleep(1)  # let a framework Python re-exec before ps is asked
    (node_dir / "node.pid").write_text(f"{proc.pid}\n")
    return proc


@pytest.mark.parametrize("form", ["cli", "module"])
def test_a_node_from_the_older_launcher_is_running_and_stop_stops_it(
    tmp_path: Path, form: str
) -> None:
    """No node.identity used to read as STOPPED, and `stop` then deleted node.pid and
    left the daemon running with nothing pointing at it."""
    root = _tree(tmp_path)
    node = _legacy_node(root, form)
    try:
        status = _launcher(root, "status")
        assert "RUNNING" in status.stdout, status.stdout
        assert "older launcher" in status.stdout
        result = _launcher(root, "stop")
        node.wait(timeout=15)
        assert "stopped" in result.stdout, result.stdout
        assert not (root / "packages" / "node" / "node.pid").exists()
    finally:
        node.kill()
        node.wait()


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


def _free_port() -> list[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return ["--port", str(sock.getsockname()[1])]


# `start` reports success only once /health answers (M-955ef6a121), so a stand-in
# node that is meant to start successfully has to serve it.
_SERVES_HEALTH = (
    "import socketserver, sys\n"
    "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
    "class Health(BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        self.send_response(200)\n"
    "        self.end_headers()\n"
    "    def log_message(self, *args):\n"
    "        pass\n"
    "port = int(sys.argv[sys.argv.index('--port') + 1])\n"
    "class QuickServer(HTTPServer):\n"
    "    # HTTPServer.server_bind calls socket.getfqdn BEFORE listening; on macOS\n"
    "    # runners that took longer than the launcher's readiness window (D23).\n"
    "    def server_bind(self):\n"
    "        socketserver.TCPServer.server_bind(self)\n"
    "        self.server_name, self.server_port = self.server_address[:2]\n"
    "QuickServer(('127.0.0.1', port), Health).serve_forever()\n"
)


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
    _fake_node(root, _SERVES_HEALTH)
    port = _free_port()
    started = _launcher(root, "start", *port)
    assert "started successfully" in started.stdout, started.stdout + started.stderr
    pid = int((root / "packages" / "node" / "node.pid").read_text().split()[0])
    try:
        assert "RUNNING" in _launcher(root, "status", *port).stdout
        result = _launcher(root, "stop", *port)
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
        + _SERVES_HEALTH,
    )
    port = _free_port()
    started = _launcher(root, "start", *port)
    assert "started successfully" in started.stdout, started.stdout + started.stderr
    pid = int((root / "packages" / "node" / "node.pid").read_text().split()[0])
    try:
        result = _launcher(root, "stop", *port)
        assert _alive(pid), (
            f"SIGKILL reached a process that was no longer the node: {result.stdout}"
        )
        assert "SIGKILL" not in result.stdout.replace("Not sending SIGKILL", "")
    finally:
        _kill(pid)


def test_a_node_main_running_from_another_checkout_survives_stop(tmp_path: Path) -> None:
    """With no node.identity, a whole-command-line match was enough, and the
    `python -m node.main` form names no path -- so `stop` killed a node.main started
    from some other directory. Its cwd must be inside this checkout."""
    (tmp_path / "this").mkdir()
    root = _tree(tmp_path / "this")
    other = tmp_path / "other"
    (other / "node").mkdir(parents=True)
    (other / "node" / "__init__.py").write_text("")
    (other / "node" / "main.py").write_text("import time\ntime.sleep(60)\n")
    stranger = subprocess.Popen(
        [sys.executable, "-m", "node.main", "--host", "0.0.0.0", "--port", "8080"],
        cwd=other,
        env={**os.environ, "PYTHONPATH": str(other)},
    )
    time.sleep(1)  # let a framework Python re-exec before ps is asked
    pid_file = root / "packages" / "node" / "node.pid"
    try:
        pid_file.write_text(f"{stranger.pid}\n")
        assert "RUNNING" not in _launcher(root, "status").stdout
        result = _launcher(root, "stop")
        time.sleep(0.2)
        assert stranger.poll() is None, f"stop killed another checkout's node: {result.stdout}"
        assert pid_file.exists(), result.stdout
    finally:
        stranger.kill()
        stranger.wait()
