"""The launcher reports a start only for a daemon that survived starting, and keeps
its log bounded across starts. Run for real against a copy in a scratch tree.

- M-0ac87f9c1c: one `kill -0` a second after launch passed a daemon that crashed a
  moment later (a port already in use, say), and the launcher said "started".
- M-2d6efcab49: node.log was appended to on every start and never rotated.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash launcher")


def _tree(tmp_path: Path, body: str) -> Path:
    (tmp_path / "scripts").mkdir()
    node = tmp_path / "packages" / "node"
    node.mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "scripts" / "launch_host_node.sh", tmp_path / "scripts")
    cli = node / ".venv" / "bin" / "public-intelligence-node"
    cli.parent.mkdir(parents=True)
    cli.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    cli.chmod(0o755)
    return tmp_path


def _launch(root: Path, action: str, port: int = 1, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [bash(), str(root / "scripts" / "launch_host_node.sh"), action, "--port", str(port)],
        env={**os.environ, "NODE_START_WAIT_SECONDS": "4", **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _kill_recorded(root: Path) -> None:
    pid_file = root / "packages" / "node" / "node.pid"
    if pid_file.exists():
        with contextlib.suppress(ProcessLookupError, ValueError):
            os.kill(int(pid_file.read_text().strip()), signal.SIGKILL)


def test_a_daemon_that_dies_during_startup_is_a_failed_start(tmp_path: Path) -> None:
    root = _tree(tmp_path, "import sys, time\ntime.sleep(2)\nsys.exit(1)\n")
    try:
        result = _launch(root, "start")
        assert "started successfully" not in result.stdout, result.stdout
        assert result.returncode != 0
    finally:
        _kill_recorded(root)


def test_a_daemon_that_stays_up_is_started(tmp_path: Path) -> None:
    root = _tree(tmp_path, _SERVES_HEALTH)
    try:
        result = _launch(root, "start", port=_free_port())
        assert "started successfully" in result.stdout, result.stdout + result.stderr
    finally:
        _kill_recorded(root)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# A daemon that answers /health on the port the launcher passes it.
_SERVES_HEALTH = """\
import socketserver, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()
        self.wfile.write(b'{"status": "healthy"}')

    def log_message(self, *args):
        pass

port = int(sys.argv[sys.argv.index("--port") + 1])
class QuickServer(HTTPServer):
    # HTTPServer.server_bind calls socket.getfqdn BEFORE listening; on macOS
    # runners that took longer than the launcher's readiness window (D23).
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


QuickServer(("127.0.0.1", port), Health).serve_forever()
"""


def test_a_daemon_that_never_answers_health_is_not_reported_started(tmp_path: Path) -> None:
    """M-955ef6a121: a live process is not a ready node. The launcher said "started
    successfully" for a daemon whose HTTP server never came up."""
    root = _tree(tmp_path, "import time\ntime.sleep(60)\n")
    try:
        result = _launch(root, "start", port=_free_port())
        assert "started successfully" not in result.stdout, result.stdout
        assert result.returncode != 0
        assert "/health" in result.stdout, result.stdout
    finally:
        _kill_recorded(root)


def test_a_daemon_that_answers_health_late_is_waited_for(tmp_path: Path) -> None:
    """The wait is bounded but not a single probe: an HTTP server that comes up after
    two seconds is still a successful start."""
    root = _tree(tmp_path, "import time\ntime.sleep(2)\n" + _SERVES_HEALTH)
    try:
        result = _launch(root, "start", port=_free_port())
        assert "started successfully" in result.stdout, result.stdout + result.stderr
        assert result.returncode == 0
    finally:
        _kill_recorded(root)


def test_a_log_past_the_cap_is_rotated_at_start(tmp_path: Path) -> None:
    root = _tree(tmp_path, "import time\ntime.sleep(60)\n")
    log = root / "packages" / "node" / "node.log"
    log.write_text("x" * 200, encoding="utf-8")
    try:
        _launch(root, "start", NODE_LOG_MAX_BYTES="100")
        rotated = log.with_name("node.log.1")
        assert rotated.is_file() and rotated.read_text() == "x" * 200
        assert not log.exists() or log.stat().st_size < 200
    finally:
        _kill_recorded(root)
