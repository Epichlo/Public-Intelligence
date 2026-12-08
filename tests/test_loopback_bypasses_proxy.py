"""Test and harness clients that dial loopback never go through a proxy (D21).

D21 keeps product traffic to local hosts off any HTTP proxy. The test code's own
clients were left out: the openai SDK, urllib and httpx all read HTTP(S)_PROXY, and
none bypasses 127.0.0.1 unless NO_PROXY says so. On a machine with a proxy set (or
offline with a dead one) the root e2e suite had 14 failures that were all the test
harness, not the product.

- `verify.sh` exports a loopback-only NO_PROXY for every step, keeping any the
  caller set and adding nothing that is not loopback.
- The container healthchecks and the CI curls that target localhost bypass proxies.
- `packages/node/examples/demo.py` decides per URL with `pi_shared.locality`.
"""

from __future__ import annotations

import ast
import http.server
import os
import re
import shlex
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent
VERIFY = REPO_ROOT / "scripts" / "verify.sh"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class _Ok(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture
def loopback_port() -> Iterator[int]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Ok)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield int(server.server_address[1])
    server.shutdown()
    server.server_close()


def _dead_proxy() -> str:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{sock.getsockname()[1]}"


def _proxied_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() != "NO_PROXY"}
    dead = _dead_proxy()
    env.update(HTTP_PROXY=dead, HTTPS_PROXY=dead, http_proxy=dead, https_proxy=dead)
    env.update(extra)
    return env


def _gate_block() -> str:
    text = VERIFY.read_text(encoding="utf-8")
    block = re.search(
        r"# >>> loopback bypasses proxies\n(.*?)# <<< loopback bypasses proxies", text, re.S
    )
    assert block, "verify.sh lost its loopback NO_PROXY block"
    return block.group(1)


_FETCH = (
    "import sys, urllib.request\n"
    "print(urllib.request.urlopen(f'http://{sys.argv[1]}:{sys.argv[2]}/', timeout=5).read())\n"
)


@pytest.mark.parametrize(
    ("upper", "lower", "kept"),
    [
        (None, None, set()),
        ("corp.example", None, {"corp.example"}),
        (None, "corp.example", {"corp.example"}),
        # The two spellings disagree: both lists are the caller's, so both survive,
        # in both variables. The lowercase entries were once dropped here.
        (
            "corp.example,a.example",
            "b.example,corp.example",
            {"corp.example", "a.example", "b.example"},
        ),
        # A literal `*` and spaces after commas are kept as the caller meant them.
        ("*", "a.example, b.example", {"*", "a.example", "b.example"}),
    ],
)
def test_the_gate_lets_loopback_clients_past_a_proxy(
    loopback_port: int, upper: str | None, lower: str | None, kept: set[str]
) -> None:
    # Set in the shell, not the process environment: Windows environment names are
    # case-insensitive, so a child process there has ONE of NO_PROXY/no_proxy and the
    # disagreeing cases could not be built. Bash variables are case-sensitive
    # everywhere, and the gate block reads bash variables (D23).
    exports = "".join(
        f"export {k}={shlex.quote(v)}\n"
        for k, v in (("NO_PROXY", upper), ("no_proxy", lower))
        if v is not None
    )
    script = (
        exports
        + _gate_block()
        + 'printf "NO_PROXY=%s\\nno_proxy=%s\\n" "$NO_PROXY" "$no_proxy"\n'
        + f'"{sys.executable}" -c {shlex.quote(_FETCH)} 127.0.0.1 {loopback_port}\n'
        + f'"{sys.executable}" -c {shlex.quote(_FETCH)} localhost {loopback_port}\n'
    )
    result = subprocess.run(
        [bash(), "-c", "set -u\n" + script],
        env=_proxied_env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("b'ok'") == 2
    values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    for name in ("NO_PROXY", "no_proxy"):
        entries = set(values[name].split(","))
        expected = LOOPBACK | kept
        # Loopback added, the caller's kept, nothing remote added.
        assert entries == expected, (name, values[name])


def test_the_gate_sets_no_proxy_before_any_step_runs() -> None:
    text = VERIFY.read_text(encoding="utf-8")
    assert text.index("# >>> loopback bypasses proxies") < text.index('run_step "')


def _healthcheck_code(source: str) -> str:
    # /health/ready since the merge with the audit branch (M-9187abab14): readiness,
    # not liveness, is what `service_healthy` must mean.
    match = re.search(
        r"urllib\.request[^\"']*?['\"]http://localhost:8000/health/ready['\"]\)", source
    )
    assert match, "healthcheck no longer probes localhost:8000/health/ready with urllib"
    line = next(ln for ln in source.splitlines() if match.group(0) in ln)
    code = re.search(r'"(import urllib\.request;[^"]*)"', line)
    assert code, line
    return code.group(1)


@pytest.mark.parametrize("path", ["packages/scheduler/Dockerfile", "docker-compose.test.yml"])
def test_container_healthchecks_bypass_a_proxy(path: str, loopback_port: int) -> None:
    code = _healthcheck_code((REPO_ROOT / path).read_text(encoding="utf-8"))
    code = code.replace("localhost:8000", f"localhost:{loopback_port}")
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=_proxied_env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_ci_curls_to_localhost_bypass_a_proxy() -> None:
    lines = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    commands = re.split(r"(?<!\\)\n", lines)
    curls = [
        c for c in commands if re.search(r"(^|[\s(])curl\s", c) and not c.strip().startswith("#")
    ]
    assert curls, "ci.yml has no curl calls; update this test"
    for command in curls:
        if "localhost" in command or "127.0.0.1" in command:
            assert "--noproxy" in command, command


def test_the_demo_decides_proxy_use_per_url() -> None:
    tree = ast.parse((REPO_ROOT / "packages/node/examples/demo.py").read_text(encoding="utf-8"))
    clients = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "AsyncClient"
    ]
    assert clients
    for call in clients:
        assert any(k.arg == "trust_env" for k in call.keywords), ast.unparse(call)
