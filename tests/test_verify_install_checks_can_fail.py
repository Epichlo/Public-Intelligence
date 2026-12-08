"""scripts/verify_install.sh's checks can fail, and it cannot wander outside its sandbox.

Everything here RUNS the real script. The gate runs it against the real installer
on every pass, but its red paths need a broken installer to show, so these run it
inside a small fake tree whose install.sh, launch_host_node.sh and bootstrap.sh
misbehave on demand (FAKE_MODE). The copy of verify_install.sh is byte-identical.

- M-162f154ce9: when both mktemp calls failed, WORK was empty and the script went on,
  so the tree copy targeted /. rsync and tar are replaced by recorders, so even the
  old code cannot write anywhere.
- M-02dc2e9dea: the dashboard leak check passed on a missing file or another key.
- M-c4e23b2c8b: the leak check was not repeated after the upgrade path.
- M-e002a56ad8: the --start check used fixed port 18080.
- M-7d491a9dbb: `install.sh --start` had no time bound. The 300 s bound itself is
  not waited out; with_deadline is run from the script's own text with 1 s.
- M-53c9d8fa77: any process answering on the port passed the health probe.
- M-8ab0994f14: the stop's result was discarded and the port never re-checked.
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
from collections.abc import Iterator
from pathlib import Path

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "verify_install.sh"
TEXT = SCRIPT.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
def test_a_failed_mktemp_stops_before_anything_is_copied(tmp_path: Path) -> None:
    fake = tmp_path / "bin"
    fake.mkdir()
    called = tmp_path / "called"
    (fake / "mktemp").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    for name in ("rsync", "tar"):
        (fake / name).write_text(
            f'#!/bin/sh\necho "$0 $*" >> "{called}"\nexit 1\n', encoding="utf-8"
        )
    for tool in fake.iterdir():
        tool.chmod(0o755)
    result = subprocess.run(
        [bash(), str(SCRIPT)],
        env={**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 1, result.stdout
    assert "could not create a scratch directory" in result.stdout
    assert not called.exists(), f"copied with an empty WORK: {called.read_text()}"


# --- the fake tree ---------------------------------------------------------

FAKE_INSTALL = r"""#!/usr/bin/env bash
set -u
FLEET=""; FORCE=false; START=false; DRY=false
while [ $# -gt 0 ]; do
    case "$1" in
        --fleet-token) FLEET="$2"; shift 2 ;;
        --scheduler-url) echo "scheduler url $2"; shift 2 ;;
        --force) FORCE=true; shift ;;
        --start) START=true; shift ;;
        --dry-run) DRY=true; shift ;;
        *) shift ;;
    esac
done
if $DRY; then echo "DRY-RUN"; exit 0; fi
mode="${FAKE_MODE:-ok}"
ENV=packages/node/.env
OWN=""; OLD_FLEET=""
if [ -f "$ENV" ]; then
    OWN="$(grep '^NODE_NETWORK_AUTH_TOKEN=' "$ENV" | cut -d= -f2-)"
    OLD_FLEET="$(grep '^NODE_FLEET_TOKEN=' "$ENV" | cut -d= -f2-)"
fi
if $FORCE || [ -z "$OWN" ]; then OWN="own-credential-$$-$RANDOM-abcdefgh"; fi
[ -n "$FLEET" ] || FLEET="$OLD_FLEET"
mkdir -p packages/node/.venv/bin
{
    echo "NODE_ID=fake-node"
    echo "NODE_NETWORK_AUTH_TOKEN=$OWN"
    if [ -n "$FLEET" ]; then echo "NODE_FLEET_TOKEN=$FLEET"; fi
} > "$ENV"
# The venv's python is the test's own interpreter, which can import `node`. When
# FAKE_PORT is set it is the port the free-port snippet "picks".
cat > packages/node/.venv/bin/python <<PY
#!/bin/sh
case "\$*" in *socket*) if [ -n "\${FAKE_PORT:-}" ]; then echo "\$FAKE_PORT"; exit 0; fi ;; esac
exec "$FAKE_PY" "\$@"
PY
chmod 755 packages/node/.venv/bin/python
ln -sf packages/node public-intelligence-node
WEB=packages/website/.env.local
if [ "$mode" != no-web-env ]; then
    if $FORCE || [ ! -f "$WEB" ]; then echo "SCHEDULER_URL=http://localhost:8000" > "$WEB"; fi
    if [ "$mode" = leak-fresh ] && $FORCE && [ -n "$FLEET" ]; then
        echo "SOME_OTHER_NAME=$FLEET" >> "$WEB"
    fi
    if [ "$mode" = leak-upgrade ] && ! $FORCE && [ -n "$FLEET" ]; then
        echo "SOME_OTHER_NAME=$FLEET" >> "$WEB"
    fi
fi
if $START; then
    echo "$NODE_PORT" > "$FAKE_RECORD/port"
    if [ "$mode" != start-dead ]; then
        nohup "$FAKE_PY" health_server.py "$NODE_PORT" >/dev/null 2>&1 &
        echo $! > packages/node/node.pid
        echo $! >> "$FAKE_RECORD/pids"
    fi
fi
exit 0
"""

FAKE_LAUNCHER = r"""#!/usr/bin/env bash
[ "${1:-}" = stop ] || exit 0
cd "$(dirname "$0")/.." || exit 1
mode="${FAKE_MODE:-ok}"
if [ "$mode" != stop-leaves ] && [ -f packages/node/node.pid ]; then
    kill "$(cat packages/node/node.pid)" 2>/dev/null
    rm -f packages/node/node.pid
fi
[ "$mode" = stop-fails ] && exit 3
exit 0
"""

FAKE_BOOTSTRAP = r"""#!/usr/bin/env bash
git clone -q "$PI_REPO" "$PI_DIR" || exit 1
cd "$PI_DIR" && bash ./install.sh "$@"
"""

HEALTH_SERVER = """import socketserver
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()

    def log_message(self, *args):
        pass


class QuickServer(HTTPServer):
    # HTTPServer.server_bind calls socket.getfqdn BEFORE listening; on macOS
    # runners that took longer than the launcher's readiness window (D23).
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


QuickServer(("127.0.0.1", int(sys.argv[1])), Health).serve_forever()
"""


@pytest.fixture
def record(tmp_path: Path) -> Iterator[Path]:
    """Where the fake installer notes its port and pids; every pid is killed after."""
    out = tmp_path / "record"
    out.mkdir()
    yield out
    pids = out / "pids"
    for pid in pids.read_text().split() if pids.exists() else []:
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(pid), signal.SIGKILL)


def _tree(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    for path, body in {
        "install.sh": FAKE_INSTALL,
        "scripts/launch_host_node.sh": FAKE_LAUNCHER,
        "scripts/bootstrap.sh": FAKE_BOOTSTRAP,
        "health_server.py": HEALTH_SERVER,
    }.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        target.chmod(0o755)
    (repo / "packages" / "website").mkdir(parents=True)
    shutil.copy2(SCRIPT, repo / "scripts" / "verify_install.sh")
    return repo


def _verify(
    tmp_path: Path, record: Path, mode: str = "ok", **env: str
) -> subprocess.CompletedProcess[str]:
    repo = _tree(tmp_path)
    return subprocess.run(
        [bash(), str(repo / "scripts" / "verify_install.sh")],
        env={
            **os.environ,
            "FAKE_MODE": mode,
            "FAKE_PY": sys.executable,
            "FAKE_RECORD": str(record),
            **env,
        },
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def _failed_with(result: subprocess.CompletedProcess[str], message: str) -> None:
    assert result.returncode == 1, result.stdout + result.stderr
    assert message in result.stdout, result.stdout


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="bash script")


@posix_only
def test_a_working_install_passes(tmp_path: Path, record: Path) -> None:
    """The control: the same harness with nothing broken goes green."""
    result = _verify(tmp_path, record)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "bootstrap.sh clones, runs install.sh, and forwards flags" in result.stdout
    port = int((record / "port").read_text())
    assert port != 18080, "the --start check used the fixed port again"


@posix_only
def test_a_missing_dashboard_env_fails(tmp_path: Path, record: Path) -> None:
    _failed_with(_verify(tmp_path, record, "no-web-env"), "wrote no dashboard env")


@posix_only
def test_the_fleet_secret_under_any_key_fails(tmp_path: Path, record: Path) -> None:
    _failed_with(
        _verify(tmp_path, record, "leak-fresh"),
        "the fleet secret was written to the dashboard env",
    )


@posix_only
def test_a_leak_on_the_upgrade_path_fails(tmp_path: Path, record: Path) -> None:
    _failed_with(
        _verify(tmp_path, record, "leak-upgrade"),
        "the rotated fleet secret was written to the dashboard env",
    )


@posix_only
def test_a_stranger_on_the_port_fails_before_start(tmp_path: Path, record: Path) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    stranger = subprocess.Popen([sys.executable, "-c", HEALTH_SERVER, str(port)])
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        result = _verify(tmp_path, record, FAKE_PORT=str(port))
    finally:
        stranger.kill()
        stranger.wait()
    _failed_with(result, "something already answers GET /health")
    assert not (record / "port").exists(), "--start ran with a stranger on the port"


@posix_only
def test_a_stop_that_fails_fails(tmp_path: Path, record: Path) -> None:
    _failed_with(_verify(tmp_path, record, "stop-fails"), "launch_host_node.sh stop exited 3")


@posix_only
def test_a_node_still_answering_after_stop_fails(tmp_path: Path, record: Path) -> None:
    _failed_with(_verify(tmp_path, record, "stop-leaves"), "still answers on :")


@posix_only
def test_with_deadline_kills_a_command_that_outlives_it() -> None:
    """The function from the script's own text, run with a 1 s deadline."""
    start = TEXT.index("with_deadline() {")
    function = TEXT[start : TEXT.index("\n}\n", start) + 3]
    began = time.monotonic()
    result = subprocess.run(
        [bash(), "-c", function + 'with_deadline 1 sleep 30; echo "rc=$?"'],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert "rc=124" in result.stdout, result.stdout + result.stderr
    assert time.monotonic() - began < 10


def test_the_start_runs_under_the_deadline() -> None:
    # Text: waiting out the real 300 s bound is not a unit test.
    assert "with_deadline 300 bash -c" in TEXT
