"""The gate's real-installer step fails closed: it is PASS or FAIL, never UNVERIFIED.

`scripts/verify_install.sh` runs `install.sh` for real, and `install.sh` pip-installs,
so the step needs a package index. For three rounds the gate tried to tell "offline"
from "broken" before running it, and each round's probe found a new way to report a
real install failure as UNVERIFIED: a reachable index without the package beside a
dead extra index, a server that closes the connection or answers with non-HTTP bytes,
a redirect to a dead port. That classification is gone. The step runs, and if it
fails for any reason, no network included, it is FAIL. A diagnostic says whether pip
appeared unable to reach an index and shows the end of its output; it never changes
the verdict. See specs/installer-index-probe-is-pip.md.

Each failure mode below is set up for real on loopback and reached by real pip. The
gate's block is cut out of `scripts/verify.sh` by its markers and run with the real
`run_step` and the real `scripts/` directory; only `verify_install.sh` is replaced, by
a stand-in that runs one real `pip install` against the configured index, because the
real one copies the whole tree and builds a venv.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import io
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent
VERIFY = REPO_ROOT / "scripts" / "verify.sh"
STEP = "install.sh (real, throwaway copy)"
PACKAGE = "piprobe"
DIAGNOSTIC = "why the installer step FAILED (information only; the verdict is FAIL either way)"
UNREACHABLE = "pip appeared unable to reach a package index"
NOT_NETWORK = "nothing in the installer's output looks like a network failure"


def _gate_block() -> str:
    text = VERIFY.read_text(encoding="utf-8")
    block = re.search(r"# >>> installer step\n(.*?)# <<< installer step", text, re.S)
    assert block, "verify.sh lost its installer step markers"
    run_step = re.search(r"^run_step\(\) \{\n.*?^\}\n", text, re.S | re.M)
    assert run_step, "verify.sh lost run_step"
    deadline = re.search(r"# >>> installer deadline\n(.*?)# <<< installer deadline", text, re.S)
    assert deadline, "verify.sh lost its installer deadline markers"
    return run_step.group(0) + deadline.group(1) + block.group(1)


def _executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


# --- a package index, and things that are not one, on loopback ----------------------


def _wheel(name: str) -> bytes:
    info = f"{name}-1.0.dist-info"
    files = {
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\n"
        "Tag: py3-none-any\n",
    }
    record = []
    for path, body in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(body.encode()).digest()).rstrip(b"=")
        record.append(f"{path},sha256={digest.decode()},{len(body.encode())}")
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = "\n".join(record) + "\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, body in files.items():
            zf.writestr(path, body)
    return buf.getvalue()


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _index_handler(
    *, has_packages: bool, redirect_to: int | None
) -> type[http.server.BaseHTTPRequestHandler]:
    """An index that serves a wheel for ANY name, or a 200 page with no files, or a 302."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parts = [p for p in self.path.split("/") if p]
            if redirect_to is not None:
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{redirect_to}{self.path}")
                self.end_headers()
                return
            if len(parts) == 2 and parts[0] == "simple":
                name = parts[1]
                wheel = f"{name}-1.0-py3-none-any.whl"
                link = f'<a href="/files/{name}/{wheel}">{wheel}</a>' if has_packages else ""
                self._send(f"<html><body>{link}</body></html>".encode(), "text/html")
            elif len(parts) == 3 and parts[0] == "files" and has_packages:
                self._send(_wheel(parts[1]), "application/octet-stream")
            else:
                self.send_response(404)
                self.end_headers()

        def _send(self, body: bytes, ctype: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            return

    return Handler


Serve = Callable[..., int]


@pytest.fixture
def serve() -> Iterator[Serve]:
    """Start a loopback server; returns its port. kind: index, empty, redirect, close, garbage."""
    stops: list[Callable[[], None]] = []

    def start(kind: str) -> int:
        if kind in {"index", "empty", "redirect"}:
            handler = _index_handler(
                has_packages=kind == "index",
                redirect_to=_closed_port() if kind == "redirect" else None,
            )
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()

            def stop_http() -> None:
                server.shutdown()
                server.server_close()

            stops.append(stop_http)
            return int(server.server_address[1])
        # A TCP listener that is not HTTP: it accepts and closes, or answers garbage.
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)

        def loop() -> None:
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                with conn:
                    conn.recv(65536)
                    if kind == "garbage":
                        conn.sendall(b"SSH-2.0-OpenSSH_9.6\r\nthis is not http\r\n")

        threading.Thread(target=loop, daemon=True).start()
        stops.append(listener.close)
        return int(listener.getsockname()[1])

    yield start
    for stop in stops:
        stop()


# --- the gate's block, run for real ---------------------------------------------------

_INSTALLER = f"""#!/usr/bin/env bash
# Stands in for verify_install.sh: one real pip install against whatever index the
# environment configures, as install.sh's pip would see it.
echo 'running install.sh for real'
python3 -m pip install --target "$PWD/target" --ignore-installed --no-deps \\
    --no-cache-dir --disable-pip-version-check --no-input --retries 1 --timeout 3 {PACKAGE}
"""


def _run_block(tmp_path: Path, **env: str) -> dict[str, str]:
    work = tmp_path / "work"
    shutil.copytree(REPO_ROOT / "scripts", work / "scripts")
    _executable(work / "scripts" / "verify_install.sh", _INSTALLER)
    # `python3` is this interpreter, for the stand-in and for anything the block runs.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").symlink_to(sys.executable)
    home = tmp_path / "home"
    home.mkdir()
    base = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith("PIP_")
        and k.upper() not in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
    }
    # The user's own pip.conf must not leak in; each test sets up the config it means.
    base.update(
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        PIP_CONFIG_FILE=os.devnull,
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
    )
    base.update(env)
    script = (
        "set -u\nFAILED=()\nPASSED=()\nSKIPPED=()\ndeclare -a RECEIPT_STEPS\n"
        f'PY="{sys.executable}"\n'
        + _gate_block()
        + 'printf "FAILED=%s\\n" "${FAILED[*]-}"\n'
        + 'printf "PASSED=%s\\n" "${PASSED[*]-}"\n'
        + 'printf "SKIPPED=%s\\n" "${SKIPPED[*]-}"\n'
        + 'printf "STEPS=%s\\n" "${RECEIPT_STEPS[*]-}"\n'
    )
    result = subprocess.run(
        [bash(), "-c", script],
        cwd=work,
        env=base,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    out = dict(
        line.split("=", 1) for line in result.stdout.splitlines() if re.match(r"^[A-Z]+=", line)
    )
    out["output"] = result.stdout + result.stderr
    return out


def _assert_fail(out: dict[str, str]) -> None:
    """The step is FAIL: recorded failed, not passed, not UNVERIFIED, and FAIL in the receipt."""
    assert "UNVERIFIED" not in out["SKIPPED"] + out["STEPS"], out["output"]
    assert out["SKIPPED"] == "", out["output"]
    assert out["FAILED"] == STEP, out["output"]
    assert out["PASSED"] == ""
    assert out["STEPS"] == f'{{"step":"{STEP}","result":"FAIL"}}'
    # The diagnostic, after the failure, with pip's own last words in it.
    assert DIAGNOSTIC in out["output"]
    assert "ERROR: No matching distribution found for piprobe" in out["output"].split(DIAGNOSTIC)[1]
    assert "Offline, this step FAILS" in out["output"]


def _url(port: int, host: str = "127.0.0.1") -> str:
    return f"http://{host}:{port}/simple/"


def test_a_working_install_is_pass(tmp_path: Path, serve: Serve) -> None:
    out = _run_block(tmp_path, PIP_INDEX_URL=_url(serve("index")))
    assert out["PASSED"] == STEP, out["output"]
    assert out["FAILED"] == ""
    assert out["SKIPPED"] == ""
    assert out["STEPS"] == f'{{"step":"{STEP}","result":"pass"}}'
    assert DIAGNOSTIC not in out["output"]


def test_a_reachable_index_without_the_package_beside_a_dead_extra_index_is_fail(
    tmp_path: Path, serve: Serve
) -> None:
    # The verifier's first case: the primary index answers 200 with no files, the extra
    # index is dead. The install cannot succeed; that is a FAIL.
    out = _run_block(
        tmp_path,
        PIP_INDEX_URL=_url(serve("empty")),
        PIP_EXTRA_INDEX_URL=_url(_closed_port()),
    )
    _assert_fail(out)
    assert UNREACHABLE in out["output"]


def test_a_reachable_index_without_the_package_is_fail_and_not_blamed_on_the_network(
    tmp_path: Path, serve: Serve
) -> None:
    out = _run_block(tmp_path, PIP_INDEX_URL=_url(serve("empty")))
    _assert_fail(out)
    assert NOT_NETWORK in out["output"]
    assert UNREACHABLE not in out["output"]


@pytest.mark.parametrize("kind", ["close", "garbage", "redirect"])
def test_a_server_that_is_not_a_working_index_is_fail(
    tmp_path: Path, serve: Serve, kind: str
) -> None:
    # Accepts TCP then closes; answers non-HTTP bytes; 302s to a dead port.
    out = _run_block(tmp_path, PIP_INDEX_URL=_url(serve(kind)))
    _assert_fail(out)
    assert UNREACHABLE in out["output"]


def test_an_unreachable_index_is_fail(tmp_path: Path) -> None:
    # Plain offline: nothing listening. FAIL, with the diagnostic saying why.
    out = _run_block(tmp_path, PIP_INDEX_URL=_url(_closed_port()))
    _assert_fail(out)
    assert UNREACHABLE in out["output"]


def test_a_dead_proxy_is_fail(tmp_path: Path, serve: Serve) -> None:
    index = serve("index")
    dead = f"http://127.0.0.1:{_closed_port()}"
    out = _run_block(
        tmp_path,
        PIP_INDEX_URL=_url(index, host="localhost"),
        HTTP_PROXY=dead,
        HTTPS_PROXY=dead,
        NO_PROXY="",
        no_proxy="",
    )
    _assert_fail(out)
    assert UNREACHABLE in out["output"]


def test_the_gate_has_no_index_probe_and_no_unverified_installer_path() -> None:
    text = VERIFY.read_text(encoding="utf-8")
    assert not (REPO_ROOT / "scripts" / "pip_index_reachable.py").exists()
    assert "pip_index_reachable" not in text
    # The block's code, not its comments, which explain why UNVERIFIED is gone.
    code = "\n".join(
        line for line in _gate_block().splitlines() if not line.lstrip().startswith("#")
    )
    assert "SKIPPED" not in code, "the installer step may not record itself as not run"
    assert "UNVERIFIED" not in code
