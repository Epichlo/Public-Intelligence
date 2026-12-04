"""Offline, the gate's real-installer step is UNVERIFIED -- never PASS, never FAIL.

`scripts/verify_install.sh` runs `install.sh` for real, and `install.sh` pip-installs
packages, so it needs a package index. Offline it failed, and the gate recorded a
code FAIL for what was a missing network. The gate now asks
`scripts/pip_index_reachable.py` first:

- index unreachable: the step does not run, the receipt's `skipped` list says
  `UNVERIFIED: ... no package index reachable`, and its step result says so too;
- index reachable: the step runs, and an install that fails is still a FAIL.

The gate's block is cut out of `scripts/verify.sh` by its markers and run with the
real `run_step`, so this tests the wiring that ships, not a copy of it.
"""

from __future__ import annotations

import http.server
import os
import re
import socket
import stat
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
VERIFY = REPO_ROOT / "scripts" / "verify.sh"
PRECHECK = REPO_ROOT / "scripts" / "pip_index_reachable.py"
STEP = "install.sh (real, throwaway copy)"


def _gate_block() -> str:
    text = VERIFY.read_text(encoding="utf-8")
    block = re.search(
        r"# >>> installer index precheck\n(.*?)# <<< installer index precheck", text, re.S
    )
    assert block, "verify.sh lost its installer index precheck markers"
    run_step = re.search(r"^run_step\(\) \{\n.*?^\}\n", text, re.S | re.M)
    assert run_step, "verify.sh lost run_step"
    return run_step.group(0) + block.group(1)


def _executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _run_block(tmp_path: Path, *, index_rc: int, install_rc: int) -> dict[str, str]:
    (tmp_path / "scripts").mkdir()
    fake_py = _executable(
        tmp_path / "fake-python", f"#!/usr/bin/env bash\necho 'index probe'\nexit {index_rc}\n"
    )
    _executable(
        tmp_path / "scripts" / "verify_install.sh",
        f"#!/usr/bin/env bash\ntouch installer-ran\nexit {install_rc}\n",
    )
    script = (
        "set -u\nFAILED=()\nPASSED=()\nSKIPPED=()\ndeclare -a RECEIPT_STEPS\n"
        f'PY="{fake_py}"\n'
        + _gate_block()
        + 'printf "FAILED=%s\\n" "${FAILED[*]-}"\n'
        + 'printf "PASSED=%s\\n" "${PASSED[*]-}"\n'
        + 'printf "SKIPPED=%s\\n" "${SKIPPED[*]-}"\n'
        + 'printf "STEPS=%s\\n" "${RECEIPT_STEPS[*]-}"\n'
    )
    result = subprocess.run(
        ["bash", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    out = dict(
        line.split("=", 1) for line in result.stdout.splitlines() if re.match(r"^[A-Z]+=", line)
    )
    out["ran"] = "yes" if (tmp_path / "installer-ran").exists() else "no"
    return out


def test_no_reachable_index_is_unverified_not_pass_and_not_fail(tmp_path: Path) -> None:
    out = _run_block(tmp_path, index_rc=1, install_rc=0)
    assert out["ran"] == "no", "the installer ran without an index"
    assert out["FAILED"] == ""
    assert out["PASSED"] == "", "a step that did not run was recorded as passed"
    assert out["SKIPPED"] == f"UNVERIFIED: {STEP}: no package index reachable"
    assert f'"step":"{STEP}","result":"UNVERIFIED: no package index reachable"' in out["STEPS"]


def test_a_reachable_index_and_a_failing_install_is_still_fail(tmp_path: Path) -> None:
    out = _run_block(tmp_path, index_rc=0, install_rc=1)
    assert out["ran"] == "yes"
    assert out["FAILED"] == STEP
    assert out["SKIPPED"] == ""


def test_a_reachable_index_and_a_working_install_is_pass(tmp_path: Path) -> None:
    out = _run_block(tmp_path, index_rc=0, install_rc=0)
    assert out["ran"] == "yes"
    assert out["PASSED"] == STEP
    assert out["FAILED"] == ""
    assert out["SKIPPED"] == ""


# --- the pre-check itself, against real sockets ---------------------------------


class _Index(http.server.BaseHTTPRequestHandler):
    status = 200

    def do_HEAD(self) -> None:
        self.send_response(type(self).status)
        self.end_headers()

    def log_message(self, *_args: object) -> None:
        return


class _NotFound(_Index):
    status = 404


@pytest.fixture(params=[_Index, _NotFound], ids=["200", "404"])
def index(request: pytest.FixtureRequest) -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), request.param)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/simple/"
    server.shutdown()
    server.server_close()


def _precheck(index_url: str, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PIP_")}
    # The index here is on loopback; a proxy from the environment is not in the way.
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY"):
        env.pop(name, None)
    env["PIP_INDEX_URL"] = index_url
    env.update(extra)
    return subprocess.run(
        [sys.executable, "-I", str(PRECHECK), "--timeout", "3"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_any_http_answer_from_the_index_is_reachable(index: str) -> None:
    result = _precheck(index)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_closed_port_is_unreachable() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    # Bound but never listening, then closed: nothing answers on it.
    result = _precheck(f"http://127.0.0.1:{port}/simple/")
    assert result.returncode == 1, result.stdout
    assert "unreachable" in result.stdout


def test_pip_no_index_means_no_index(index: str) -> None:
    result = _precheck(index, PIP_NO_INDEX="1")
    assert result.returncode == 1
    assert "PIP_NO_INDEX" in result.stdout
