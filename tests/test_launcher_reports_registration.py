"""The launcher says whether the node registered with the Scheduler, and why not.

`start` reported a running daemon and nothing else, so a wrong fleet token was a
401 loop only the log showed. The node reports the reason on `/health/ready`; the
launcher now prints it. Run for real against a copy of the launcher, with a small
HTTP server standing in for the node.
See specs/launcher-says-whether-the-node-registered.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from posix_shell import bash
from process_kill import kill_hard

REPO_ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("curl") is None, reason="bash launcher, needs curl"
)

# Stands in for the node: answers /health, and /health/ready with READY (or 404).
NODE_STAND_IN = """
import json, socketserver, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

READY = {ready!r}
STATUS = {status!r}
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
        self.send_response(STATUS if self.path == "/health/ready" else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

class QuickServer(HTTPServer):
    # HTTPServer.server_bind calls socket.getfqdn BEFORE listening; on macOS
    # runners that took longer than the launcher's readiness window (D23).
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

QuickServer(("127.0.0.1", PORT), Handler).serve_forever()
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
    def __init__(self, root: Path, ready: dict[str, object] | None, status: int = 200) -> None:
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
            f"#!{sys.executable}\n{NODE_STAND_IN.format(ready=payload, status=status)}",
            encoding="utf-8",
        )
        cli.chmod(0o755)

    def run(self, action: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                bash(),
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
            with contextlib.suppress(ValueError):
                kill_hard(int(pid_file.read_text().strip()))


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


# --- The node's real answer -------------------------------------------------
#
# Everything above feeds the launcher a readiness body written for the test, served
# with a 200. A real node that has not registered answers 503, and its hints are
# the node's own sentences. These tests take the body and the status from the
# node's real `/health/ready`, after its real Scheduler client was really refused.


async def _real_readiness(scheduler_answer: int | None) -> tuple[int, dict[str, object]]:
    """What a real node answers on /health/ready after the Scheduler said this."""
    from unittest.mock import AsyncMock, MagicMock

    import httpx
    from fastapi.testclient import TestClient
    from node.clients.scheduler import SchedulerClient, SchedulerError
    from node.core.configuration import Settings
    from node.main import app
    from node.models import NodeInfo
    from node.models.gpu_info import cpu_only_gpu
    from node.runtime import Runtime

    def scheduler(request: httpx.Request) -> httpx.Response:
        if scheduler_answer is None:
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(scheduler_answer, json={"detail": "the Scheduler's own words"})

    settings = Settings(node_id="test-node", hostname="localhost", region="local")
    ollama = AsyncMock()
    ollama.health.return_value = True
    async with httpx.AsyncClient(transport=httpx.MockTransport(scheduler)) as http:
        runtime = Runtime(
            settings=settings,
            scheduler_client=SchedulerClient(settings, client=http),
            ollama_client=ollama,
            zenoh_client=MagicMock(),
        )
        info = NodeInfo(
            node_id="test-node",
            hostname="localhost",
            region="local",
            ip_address="127.0.0.1",
            cpu_cores=4,
            ram_total_gb=8.0,
            gpu=cpu_only_gpu(),
            available_models=[],
        )
        with pytest.raises(SchedulerError):
            await runtime._attempt_registration(info)
    runtime.is_running = True

    saved = {k: getattr(app.state, k, None) for k in ("runtime", "ollama_client")}
    app.state.runtime = runtime
    app.state.ollama_client = ollama
    try:
        response = TestClient(app).get("/health/ready")
    finally:
        for key, value in saved.items():
            setattr(app.state, key, value)
    body: dict[str, object] = response.json()
    return response.status_code, body


@pytest.mark.parametrize(
    ("scheduler_answer", "kind"),
    [
        (401, "Scheduler HTTP 401"),
        (403, "Scheduler HTTP 403"),
        (422, "Scheduler HTTP 422"),
        (500, "Scheduler HTTP 500"),
        (None, "Scheduler unreachable"),
    ],
)
def test_the_launcher_prints_what_a_real_refused_node_answers(
    tmp_path: Path, scheduler_answer: int | None, kind: str
) -> None:
    from node.api.inference import registration_problem

    status_code, body = asyncio.run(_real_readiness(scheduler_answer))
    # The premise: this is the node's own answer, and it is not a 200.
    assert status_code == 503
    assert body["scheduler_registered"] is False
    assert body["registration_error"] == kind
    hint = body["registration_hint"]
    assert isinstance(hint, str) and hint
    assert hint in {
        problem["hint"]
        for problem in (
            registration_problem(f"failed with status {scheduler_answer}: x"),
            registration_problem("connection refused"),
        )
        if problem
    }

    launcher = Launcher(tmp_path, body, status=status_code)
    try:
        started = launcher.run("start")
        status = launcher.run("status")
    finally:
        launcher.kill()

    for result in (started, status):
        lines = _registration_lines(result.stdout)
        assert lines == [f"Registration: NOT registered with the Scheduler ({kind})."], (
            result.stdout + result.stderr
        )
        # The whole hint, as the node wrote it: quotes, brackets and all.
        assert f"  {hint}" in result.stdout.splitlines(), result.stdout
    assert "the Scheduler's own words" not in started.stdout + status.stdout
    assert started.returncode == 0
    assert status.returncode == 0
