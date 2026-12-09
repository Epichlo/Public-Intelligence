"""install.ps1 says whether the node registered, as install.sh does (ROADMAP N4).

`install.sh --start` ends with the launcher's `report_registration`, which reads
the node's own `/health/ready` and prints one `Registration:` line. install.ps1
launched the node and said only that it answered `/health`. These tests take
`Write-Registration` out of install.ps1 with PowerShell's own parser and run it
under `pwsh` against a small HTTP server standing in for the node, with the same
cases and the same expected lines as tests/test_launcher_reports_registration.py.

Without `pwsh` on PATH the behaviour tests skip, and a skip is not a pass. GitHub's
runner images ship PowerShell 7, so CI's `verify` matrix runs them.
See specs/install-ps1-reports-registration.md and D27.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import socket
import socketserver
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_PS1 = REPO_ROOT / "install.ps1"
PWSH = shutil.which("pwsh")
needs_pwsh = pytest.mark.skipif(
    PWSH is None, reason="pwsh is not on PATH: install.ps1's behaviour was NOT exercised"
)

REGISTERED = {"scheduler_registered": True, "registration_error": None, "registration_hint": None}
REFUSED = {
    "scheduler_registered": False,
    "registration_error": "Scheduler HTTP 401",
    "registration_hint": "The fleet token was refused. Set NODE_FLEET_TOKEN and restart.",
}
PENDING = {"scheduler_registered": False, "registration_error": None, "registration_hint": None}

# Extracts the function from the real file (not a copy) and runs it once.
RUNNER = r"""
param([string]$Installer, [string]$Url)
$ErrorActionPreference = "Stop"
$Ast = [System.Management.Automation.Language.Parser]::ParseFile($Installer, [ref]$null, [ref]$null)
$Fn = $Ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Write-Registration' }, $true)
if (-not $Fn) { Write-Host "NO-FUNCTION"; exit 97 }
. ([scriptblock]::Create($Fn.Extent.Text))
Write-Registration -ReadyUrl $Url
Write-Host "RETURNED"
exit 0
"""


class _QuickServer(HTTPServer):
    # HTTPServer.server_bind calls socket.getfqdn, slow on some runners (D23).
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), int(port)


@contextmanager
def _node(body: bytes | None, status: int = 200) -> Iterator[str]:
    """A stand-in node answering /health/ready with BODY and STATUS (404 if None)."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/health/ready" or body is None:
                self.send_error(404)
                return
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = _QuickServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/health/ready"
    finally:
        server.shutdown()
        server.server_close()


def _report(url: str, tmp_path: Path) -> tuple[subprocess.CompletedProcess[str], float]:
    assert PWSH is not None
    runner = tmp_path / "run.ps1"
    runner.write_text(RUNNER, encoding="utf-8")
    started = time.monotonic()
    result = subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(runner), str(INSTALL_PS1), url],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return result, time.monotonic() - started


def _registration_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if line.startswith("Registration:")]


def _assert_reported_and_returned(result: subprocess.CompletedProcess[str]) -> None:
    # It reports; it never exits, throws or gates.
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1:] == ["RETURNED"], result.stdout + result.stderr


@needs_pwsh
def test_a_registered_node_is_reported_as_registered(tmp_path: Path) -> None:
    with _node(json.dumps(REGISTERED).encode()) as url:
        result, _ = _report(url, tmp_path)
    _assert_reported_and_returned(result)
    assert _registration_lines(result.stdout) == ["Registration: registered with the Scheduler."]


@needs_pwsh
def test_a_refused_node_is_told_why_and_what_to_change(tmp_path: Path) -> None:
    with _node(json.dumps(REFUSED).encode(), status=503) as url:
        result, _ = _report(url, tmp_path)
    _assert_reported_and_returned(result)
    assert _registration_lines(result.stdout) == [
        "Registration: NOT registered with the Scheduler (Scheduler HTTP 401)."
    ], result.stdout
    assert "  The fleet token was refused. Set NODE_FLEET_TOKEN and restart." in (
        result.stdout.splitlines()
    )


@needs_pwsh
def test_a_node_that_has_not_registered_yet_is_not_called_registered(tmp_path: Path) -> None:
    with _node(json.dumps(PENDING).encode(), status=503) as url:
        result, _ = _report(url, tmp_path)
    _assert_reported_and_returned(result)
    lines = _registration_lines(result.stdout)
    assert len(lines) == 1, result.stdout
    assert lines[0].startswith("Registration: not registered yet")
    assert f"curl.exe -s {url}" in result.stdout


@needs_pwsh
@pytest.mark.parametrize(
    ("body", "status"),
    [
        (None, 404),
        (b"<html>not json</html>", 200),
        (json.dumps({"status": "ok"}).encode(), 200),
    ],
)
def test_an_unreadable_readiness_answer_is_unknown(
    tmp_path: Path, body: bytes | None, status: int
) -> None:
    with _node(body, status) as url:
        result, _ = _report(url, tmp_path)
    _assert_reported_and_returned(result)
    assert _registration_lines(result.stdout) == [f"Registration: unknown (could not read {url})."]


@needs_pwsh
@pytest.mark.parametrize("claimed", ["true", 1, "yes"])
def test_only_a_json_true_is_believed(tmp_path: Path, claimed: object) -> None:
    # The launcher's regex wants a bare `true`; anything else is not registered.
    with _node(json.dumps({"scheduler_registered": claimed}).encode()) as url:
        result, _ = _report(url, tmp_path)
    _assert_reported_and_returned(result)
    lines = _registration_lines(result.stdout)
    assert len(lines) == 1, result.stdout
    assert lines[0].startswith("Registration: not registered yet"), result.stdout


@needs_pwsh
def test_nothing_listening_is_unknown(tmp_path: Path) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/health/ready"
    result, _ = _report(url, tmp_path)
    _assert_reported_and_returned(result)
    assert _registration_lines(result.stdout) == [f"Registration: unknown (could not read {url})."]


@needs_pwsh
def test_a_node_that_never_answers_is_unknown_within_a_bounded_time(tmp_path: Path) -> None:
    # Accepts the connection (the kernel completes the handshake) and never replies.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/health/ready"
        result, elapsed = _report(url, tmp_path)
    _assert_reported_and_returned(result)
    assert _registration_lines(result.stdout) == [f"Registration: unknown (could not read {url})."]
    # 3 s request timeout plus pwsh start-up; it must not hang the installer.
    assert elapsed < 15, elapsed


@needs_pwsh
def test_no_token_in_the_body_is_echoed(tmp_path: Path) -> None:
    secret = "f00dfacecafebeef0123456789abcdef"
    body = {**REFUSED, "node_network_auth_token": secret, "detail": f"Bearer {secret}"}
    with _node(json.dumps(body).encode(), status=503) as url:
        result, _ = _report(url, tmp_path)
    _assert_reported_and_returned(result)
    assert secret not in result.stdout + result.stderr


@needs_pwsh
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
def test_install_ps1_prints_what_a_real_refused_node_answers(
    tmp_path: Path, scheduler_answer: int | None, kind: str
) -> None:
    """The node's real /health/ready (503) after its real Scheduler client was refused."""
    from test_launcher_reports_registration import _real_readiness

    status_code, body = asyncio.run(_real_readiness(scheduler_answer))
    assert status_code == 503
    hint = body["registration_hint"]
    assert isinstance(hint, str) and hint

    with _node(json.dumps(body).encode(), status=status_code) as url:
        result, _ = _report(url, tmp_path)
    _assert_reported_and_returned(result)
    # An unreachable Scheduler fails closed: reported as NOT registered.
    assert _registration_lines(result.stdout) == [
        f"Registration: NOT registered with the Scheduler ({kind})."
    ], result.stdout + result.stderr
    assert f"  {hint}" in result.stdout.splitlines(), result.stdout
    assert "the Scheduler's own words" not in result.stdout


def test_install_ps1_reports_registration_after_the_launch_and_does_not_gate_on_it() -> None:
    """Static: runs without pwsh. Holds the call site the behaviour tests cannot reach."""
    text = INSTALL_PS1.read_text(encoding="utf-8")
    calls = re.findall(r"^Write-Registration -ReadyUrl (.+)$", text, flags=re.MULTILINE)
    assert calls == ['"http://127.0.0.1:$NodePort/health/ready"'], calls
    launched = text.index("[OK] Host Node daemon launched successfully")
    call = text.index("\nWrite-Registration -ReadyUrl")
    assert launched < call, "the line must come after the daemon answered /health"
    # After the call nothing exits non-zero: the line reports, it does not gate.
    assert not re.search(r"^\s*exit\s+[1-9]", text[call:], flags=re.MULTILINE)
    fn = text[text.index("function Write-Registration") :]
    body = fn[: fn.index("\n}\n")]
    assert "UseProxy = $false" in body, "loopback must not be proxied (D21, curl --noproxy)"
    assert not re.search(r"\b(exit|throw)\b", body), "the report must never end the installer"
