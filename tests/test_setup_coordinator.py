"""`scripts/setup_coordinator.py` produces a coordinator that starts and serves.

Standing up a Scheduler meant generating two tokens and a keypair by hand and
knowing five setting names. This runs the script for real, starts the Scheduler it
configured as a separate process, and uses it. See specs/coordinator-first-run.md.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "setup_coordinator.py"

EXPECTED_KEYS = {
    "SCHEDULER_NETWORK_AUTH_TOKEN",
    "SCHEDULER_OPERATOR_TOKEN",
    "SCHEDULER_JWT_PUBLIC_KEY_PATH",
    "SCHEDULER_JWT_PRIVATE_KEY_PATH",
    "SCHEDULER_DATABASE_PATH",
}


def run_setup(directory: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--dir", str(directory), "--key-dir", str(directory / "k")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def read_env(path: Path) -> dict[str, str]:
    pairs = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            pairs[key] = value
    return pairs


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request(
    method: str, url: str, headers: dict[str, str], body: dict[str, object] | None = None
) -> tuple[int, str]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


@pytest.fixture
def configured(tmp_path: Path) -> tuple[Path, subprocess.CompletedProcess[str]]:
    return tmp_path, run_setup(tmp_path)


def test_it_writes_a_private_env_file_with_every_setting(
    configured: tuple[Path, subprocess.CompletedProcess[str]],
) -> None:
    directory, result = configured
    assert result.returncode == 0, result.stderr

    env_file = directory / ".env"
    assert set(read_env(env_file)) == EXPECTED_KEYS
    if sys.platform != "win32":
        assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
        private = Path(read_env(env_file)["SCHEDULER_JWT_PRIVATE_KEY_PATH"])
        assert stat.S_IMODE(private.stat().st_mode) == 0o600


def test_every_path_it_writes_is_absolute_and_exists(
    configured: tuple[Path, subprocess.CompletedProcess[str]],
) -> None:
    directory, _ = configured
    env = read_env(directory / ".env")

    for key in ("SCHEDULER_JWT_PUBLIC_KEY_PATH", "SCHEDULER_JWT_PRIVATE_KEY_PATH"):
        assert Path(env[key]).is_absolute()
        assert Path(env[key]).is_file()
    assert Path(env["SCHEDULER_DATABASE_PATH"]).is_absolute()


def test_it_prints_no_secret(configured: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    directory, result = configured
    env = read_env(directory / ".env")
    printed = result.stdout + result.stderr

    assert env["SCHEDULER_NETWORK_AUTH_TOKEN"] not in printed
    assert env["SCHEDULER_OPERATOR_TOKEN"] not in printed
    assert "PRIVATE KEY" not in printed


def test_the_two_tokens_are_long_and_different(
    configured: tuple[Path, subprocess.CompletedProcess[str]],
) -> None:
    directory, _ = configured
    env = read_env(directory / ".env")

    assert len(env["SCHEDULER_NETWORK_AUTH_TOKEN"]) >= 48
    assert len(env["SCHEDULER_OPERATOR_TOKEN"]) >= 48
    assert env["SCHEDULER_NETWORK_AUTH_TOKEN"] != env["SCHEDULER_OPERATOR_TOKEN"]


def test_a_second_run_changes_nothing_and_says_so(
    configured: tuple[Path, subprocess.CompletedProcess[str]],
) -> None:
    directory, _ = configured
    before = (directory / ".env").read_bytes()

    again = run_setup(directory)

    assert again.returncode == 1
    assert "already exists" in again.stderr
    assert (directory / ".env").read_bytes() == before


@pytest.fixture
def running(tmp_path: Path) -> Iterator[tuple[str, dict[str, str]]]:
    assert run_setup(tmp_path).returncode == 0
    port = free_port()
    environment = {
        k: v for k, v in os.environ.items() if not k.startswith(("SCHEDULER_", "PYTEST_"))
    }
    # The mesh listener is not what is under test; keep it off the default port.
    environment["SCHEDULER_ZENOH_LISTEN_ENDPOINTS"] = json.dumps([f"tcp/127.0.0.1:{free_port()}"])
    log = (tmp_path / "scheduler.log").open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "scheduler.main", "--host", "127.0.0.1", "--port", str(port)],
        cwd=tmp_path,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            assert process.poll() is None, (tmp_path / "scheduler.log").read_text()[-2000:]
            try:
                if request("GET", f"{url}/health", {})[0] == 200:
                    break
            except OSError:
                pass
            assert time.monotonic() < deadline, "the Scheduler never answered /health"
            time.sleep(0.2)
        yield url, read_env(tmp_path / ".env")
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()


def test_the_configured_scheduler_starts_issues_a_credential_and_honours_it(
    running: tuple[str, dict[str, str]],
) -> None:
    url, env = running
    operator = {
        "X-Network-Auth-Token": env["SCHEDULER_NETWORK_AUTH_TOKEN"],
        "X-Operator-Token": env["SCHEDULER_OPERATOR_TOKEN"],
    }

    status, body = request("POST", f"{url}/v1/credentials", operator, {"tenant_id": "dev"})
    assert status == 201, body
    token = json.loads(body)["token"]

    # No node is registered, so a signed request gets as far as "nobody serves that"
    # and an unsigned one is stopped at the door.
    chat: dict[str, object] = {
        "model": "no-such-model",
        "messages": [{"role": "user", "content": "hi"}],
    }
    status, body = request(
        "POST", f"{url}/v1/chat/completions", {"Authorization": f"Bearer {token}"}, chat
    )
    assert status == 503, body

    status, _ = request(
        "POST", f"{url}/v1/chat/completions", {"Authorization": "Bearer not-a-token"}, chat
    )
    assert status == 401


def test_the_state_file_lands_where_the_env_file_says(
    running: tuple[str, dict[str, str]],
) -> None:
    _, env = running

    assert Path(env["SCHEDULER_DATABASE_PATH"]).is_file()
