"""The launcher says whether the node registered with the Scheduler, and why not.

`start` reported a running daemon and nothing else, so a wrong fleet token was a
401 loop only the log showed. The node reports the reason on `/health/ready`; the
launcher now prints it. Run for real against a copy of the launcher, with a small
HTTP server standing in for the node.
See specs/launcher-says-whether-the-node-registered.md.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("curl") is None, reason="bash launcher, needs curl"
)

# Stands in for the node: answers /health, and /health/ready with READY (or 404).
NODE_STAND_IN = """
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

READY = {ready!r}
PORT = int(sys.argv[sys.argv.index("--port") + 1])

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            body = b'{{"status": "ok"}}'
        elif self.path == "/health/ready" and READY is not None:
            body = json.dumps(json.loads(READY)).encode()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
"""

REGISTERED = {"scheduler_registered": True, "registration_error": None, "registration_hint": None}
REFUSED = {
    "scheduler_registered": False,
    "registration_error": "Scheduler HTTP 401",
    "registration_hint": "The fleet token was refused. Set NODE_FLEET_TOKEN and restart.",
}
PENDING = {"scheduler_registered": False, "registration_error": None, "registration_hint": None}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Launcher:
    def __init__(self, root: Path, ready: dict[str, object] | None) -> None:
        self.root = root
        self.port = _free_port()
        (root / "scripts").mkdir()
        node = root / "packages" / "node"
        node.mkdir(parents=True)
        shutil.copy2(REPO_ROOT / "scripts" / "launch_host_node.sh", root / "scripts")
        cli = node / ".venv" / "bin" / "public-intelligence-node"
        cli.parent.mkdir(parents=True)
        payload = json.dumps(ready) if ready is not None else None
        cli.write_text(
            f"#!{sys.executable}\n{NODE_STAND_IN.format(ready=payload)}", encoding="utf-8"
        )
        cli.chmod(0o755)

    def run(self, action: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "bash",
                str(self.root / "scripts" / "launch_host_node.sh"),
                action,
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
            ],
            env={**os.environ, "NODE_START_WAIT_SECONDS": "8"},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def kill(self) -> None:
        pid_file = self.root / "packages" / "node" / "node.pid"
        if pid_file.exists():
            with contextlib.suppress(ProcessLookupError, ValueError):
                os.kill(int(pid_file.read_text().strip()), signal.SIGKILL)


@pytest.fixture
def launcher(request: pytest.FixtureRequest, tmp_path: Path) -> Launcher:
    made = Launcher(tmp_path, request.param)
    request.addfinalizer(made.kill)
    return made


def _registration_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if line.startswith("Registration:")]


@pytest.mark.parametrize("launcher", [REGISTERED], indirect=True)
def test_a_registered_node_is_reported_as_registered(launcher: Launcher) -> None:
    started = launcher.run("start")
    status = launcher.run("status")

    assert started.returncode == 0, started.stdout + started.stderr
    assert "started successfully" in started.stdout
    for result in (started, status):
        assert _registration_lines(result.stdout) == [
            "Registration: registered with the Scheduler."
        ], result.stdout
    assert status.returncode == 0


@pytest.mark.parametrize("launcher", [REFUSED], indirect=True)
def test_a_refused_node_is_told_why_and_what_to_change(launcher: Launcher) -> None:
    started = launcher.run("start")
    status = launcher.run("status")

    for result in (started, status):
        lines = _registration_lines(result.stdout)
        assert len(lines) == 1, result.stdout
        assert lines[0].startswith("Registration: NOT registered")
        assert "Scheduler HTTP 401" in lines[0]
        assert "Set NODE_FLEET_TOKEN and restart." in result.stdout
    # It reports; it does not gate. The daemon is up and retrying.
    assert started.returncode == 0
    assert "started successfully" in started.stdout
    assert status.returncode == 0


@pytest.mark.parametrize("launcher", [PENDING], indirect=True)
def test_a_node_that_has_not_registered_yet_is_not_called_registered(launcher: Launcher) -> None:
    started = launcher.run("start")

    lines = _registration_lines(started.stdout)
    assert len(lines) == 1, started.stdout
    assert lines[0].startswith("Registration: not registered yet")
    assert "launch_host_node.sh status" in started.stdout
    assert started.returncode == 0


@pytest.mark.parametrize("launcher", [None], indirect=True)
def test_an_unreadable_readiness_answer_is_unknown_not_registered(launcher: Launcher) -> None:
    started = launcher.run("start")

    lines = _registration_lines(started.stdout)
    assert len(lines) == 1, started.stdout
    assert lines[0].startswith("Registration: unknown")
    assert started.returncode == 0
    assert "started successfully" in started.stdout
