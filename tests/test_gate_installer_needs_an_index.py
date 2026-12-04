"""Offline, the gate's real-installer step is UNVERIFIED -- and ONLY offline.

`scripts/verify_install.sh` runs `install.sh` for real, and `install.sh` pip-installs
packages, so it needs a package index. The gate asks `scripts/pip_index_reachable.py`
first, and that script asks pip itself (`pip install --dry-run`), so it sees exactly the
config, credentials and CA bundle the install will:

- exit 0, pip fetched a package: the step runs, and a failed install is a FAIL;
- exit 1, pip could not open a connection: the step is UNVERIFIED;
- exit 2, pip failed any other way (TLS, 401, 404, crash): the gate records a FAIL.

The probe used to be urllib code of its own, and every place it disagreed with pip
could mask a broken install as UNVERIFIED. These tests run the real probe against a
real index on loopback, with each of those disagreements set up.

The gate's block is cut out of `scripts/verify.sh` by its markers and run with the
real `run_step`, so this tests the wiring that ships, not a copy of it.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import http.server
import io
import ipaddress
import os
import re
import socket
import ssl
import stat
import subprocess
import sys
import threading
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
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


@pytest.mark.parametrize("index_rc", [2, 3, 127])
def test_a_probe_that_broke_for_a_non_network_reason_is_fail(tmp_path: Path, index_rc: int) -> None:
    # Only exit 1 -- "pip could not open a connection" -- may become UNVERIFIED.
    out = _run_block(tmp_path, index_rc=index_rc, install_rc=0)
    assert out["ran"] == "no"
    assert out["FAILED"] == STEP
    assert out["SKIPPED"] == ""
    assert f'"step":"{STEP}","result":"FAIL"' in out["STEPS"]


# --- the probe itself: real pip against a real index on loopback --------------------

PACKAGE = "piprobe"
WHEEL = f"{PACKAGE}-1.0-py3-none-any.whl"


def _wheel() -> bytes:
    info = f"{PACKAGE}-1.0.dist-info"
    files = {
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {PACKAGE}\nVersion: 1.0\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\n"
        "Tag: py3-none-any\n",
    }
    record = []
    for name, body in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(body.encode()).digest()).rstrip(b"=")
        record.append(f"{name},sha256={digest.decode()},{len(body.encode())}")
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = "\n".join(record) + "\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, body in files.items():
            zf.writestr(name, body)
    return buf.getvalue()


@dataclass
class Index:
    url: str
    netloc: str
    ca: Path | None = None


def _handler(
    wheel: bytes, auth: str | None, status: int
) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if auth is not None:
                expected = "Basic " + base64.b64encode(auth.encode()).decode()
                if self.headers.get("Authorization") != expected:
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", 'Basic realm="index"')
                    self.end_headers()
                    return
            if status != 200:
                self.send_response(status)
                self.end_headers()
                return
            if self.path.rstrip("/") == f"/simple/{PACKAGE}":
                body = f'<html><body><a href="/files/{WHEEL}">{WHEEL}</a></body></html>'.encode()
                ctype = "text/html"
            elif self.path == f"/files/{WHEEL}":
                body, ctype = wheel, "application/octet-stream"
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            return

    return Handler


def _self_signed(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A private CA and a server certificate for 127.0.0.1 signed by it."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.datetime.now(datetime.UTC)

    def build(subject: str, issuer: str, public: object, signer: object, *, ca: bool) -> object:
        builder = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
            .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)]))
            .public_key(public)  # type: ignore[arg-type]
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        )
        if ca:
            builder = builder.add_extension(
                x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                critical=True,
            )
        else:
            builder = builder.add_extension(
                x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                critical=False,
            ).add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
            )
        return builder.sign(signer, hashes.SHA256())  # type: ignore[arg-type]

    ca_key = ec.generate_private_key(ec.SECP256R1())
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    ca = build("test index CA", "test index CA", ca_key.public_key(), ca_key, ca=True)
    leaf = build("127.0.0.1", "test index CA", leaf_key.public_key(), ca_key, ca=False)
    ca_path, leaf_path, key_path = tmp_path / "ca.crt", tmp_path / "leaf.crt", tmp_path / "leaf.k"
    ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))  # type: ignore[attr-defined]
    leaf_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))  # type: ignore[attr-defined]
    key_path.write_bytes(
        leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return ca_path, leaf_path, key_path


@pytest.fixture
def serve(tmp_path: Path) -> Iterator[object]:
    servers: list[http.server.ThreadingHTTPServer] = []

    def start(*, auth: str | None = None, tls: bool = False, status: int = 200) -> Index:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _handler(_wheel(), auth, status))
        ca = None
        if tls:
            ca, leaf, key = _self_signed(tmp_path)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(leaf, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        netloc = f"127.0.0.1:{server.server_address[1]}"
        scheme = "https" if tls else "http"
        return Index(url=f"{scheme}://{netloc}/simple/", netloc=netloc, ca=ca)

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _probe(tmp_path: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """The real probe, run with real pip, from an environment with no stray pip config."""
    base = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith("PIP_")
        and k.upper() not in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
    }
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    # The user's own pip.conf must not leak in; the tests set up the config they mean.
    base.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"))
    base.setdefault("PIP_CONFIG_FILE", os.devnull)
    base.update(env)
    return subprocess.run(
        [
            sys.executable,
            "-I",
            str(PRECHECK),
            "--timeout",
            "3",
            "--python",
            sys.executable,
            "--package",
            PACKAGE,
        ],
        env=base,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def _says(result: subprocess.CompletedProcess[str], code: int) -> None:
    assert result.returncode == code, (result.returncode, result.stdout, result.stderr)


def test_a_reachable_index_is_reachable(tmp_path: Path, serve: object) -> None:
    index = serve()  # type: ignore[operator]
    _says(_probe(tmp_path, PIP_INDEX_URL=index.url), 0)


def test_an_unreachable_index_is_unverified(tmp_path: Path) -> None:
    result = _probe(tmp_path, PIP_INDEX_URL=f"http://127.0.0.1:{_closed_port()}/simple/")
    _says(result, 1)
    assert "no package index reachable" in result.stdout


def test_an_unreachable_proxy_is_unverified(tmp_path: Path, serve: object) -> None:
    index = serve()  # type: ignore[operator]
    port = _closed_port()
    result = _probe(
        tmp_path,
        PIP_INDEX_URL=index.url.replace("127.0.0.1", "localhost"),
        HTTP_PROXY=f"http://127.0.0.1:{port}",
        NO_PROXY="",
    )
    _says(result, 1)


def test_a_private_index_in_pip_conf_is_the_one_probed(tmp_path: Path, serve: object) -> None:
    # The index is set ONLY in a pip.conf. PyPI is behind a dead proxy, so a probe that
    # dials PyPI instead of the configured index answers "unreachable".
    index = serve()  # type: ignore[operator]
    conf = tmp_path / "pip.conf"
    conf.write_text(f"[global]\nindex-url = {index.url}\ntimeout = 3\n", encoding="utf-8")
    dead = f"http://127.0.0.1:{_closed_port()}"
    env = {"PIP_CONFIG_FILE": str(conf), "HTTPS_PROXY": dead, "NO_PROXY": "127.0.0.1"}
    _says(_probe(tmp_path, **env), 0)
    # And the other way: the configured index is down while PyPI is not consulted.
    conf.write_text(f"[global]\nindex-url = {dead}/simple/\n", encoding="utf-8")
    _says(_probe(tmp_path, PIP_CONFIG_FILE=str(conf)), 1)


def test_an_index_in_the_install_section_of_pip_conf_is_probed(
    tmp_path: Path, serve: object
) -> None:
    # pip install reads [install]; the probe's `pip download` must see it too, or the
    # probe and the install would be asking different indexes.
    index = serve()  # type: ignore[operator]
    conf = tmp_path / "pip.conf"
    conf.write_text(f"[install]\nindex-url = {index.url}\n", encoding="utf-8")
    dead = f"http://127.0.0.1:{_closed_port()}"
    _says(_probe(tmp_path, PIP_CONFIG_FILE=str(conf), HTTPS_PROXY=dead, NO_PROXY="127.0.0.1"), 0)


def test_a_credentialed_index_url_is_probed_with_its_credentials(
    tmp_path: Path, serve: object
) -> None:
    index = serve(auth="user:p@ss:word")  # type: ignore[operator]
    good = f"http://user:p%40ss%3Aword@{index.netloc}/simple/"
    _says(_probe(tmp_path, PIP_INDEX_URL=good), 0)
    # Wrong credentials: the index answered, the install would fail. FAIL, not UNVERIFIED.
    bad = f"http://user:wrong@{index.netloc}/simple/"
    _says(_probe(tmp_path, PIP_INDEX_URL=bad), 2)
    # A credentialed URL urllib cannot parse once took the old probe down with an
    # uncaught InvalidURL, and the gate called that UNVERIFIED.
    raw = f"http://user:p@ss:word@{index.netloc}/simple/"
    assert _probe(tmp_path, PIP_INDEX_URL=raw).returncode != 1


def test_a_custom_ca_is_honoured_and_a_tls_failure_is_fail(tmp_path: Path, serve: object) -> None:
    index = serve(tls=True)  # type: ignore[operator]
    _says(_probe(tmp_path, PIP_INDEX_URL=index.url, PIP_CERT=str(index.ca)), 0)
    # Without the CA, pip cannot verify the index. That is not an outage: the install
    # would fail the same way, so it must not be masked as UNVERIFIED.
    result = _probe(tmp_path, PIP_INDEX_URL=index.url)
    _says(result, 2)
    assert "not the network" in result.stdout


@pytest.mark.parametrize("status", [404, 403, 500])
def test_an_index_that_answers_with_an_error_is_fail(
    tmp_path: Path, serve: object, status: int
) -> None:
    index = serve(status=status)  # type: ignore[operator]
    _says(_probe(tmp_path, PIP_INDEX_URL=index.url), 2)


def test_pip_no_index_is_fail_not_unverified(tmp_path: Path, serve: object) -> None:
    # PIP_NO_INDEX means the install has no index at all; that is configuration, not a
    # network outage, and install.sh would fail with it.
    index = serve()  # type: ignore[operator]
    _says(_probe(tmp_path, PIP_INDEX_URL=index.url, PIP_NO_INDEX="1"), 2)


def test_an_interpreter_without_pip_is_fail(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-I", str(PRECHECK), "--python", str(tmp_path / "no-such-python")],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    _says(result, 2)


def test_the_gate_probes_with_the_installers_interpreter() -> None:
    block = _gate_block()
    assert "pip_index_reachable.py" in block
    install_sh = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
    # install.sh builds its venv with `python3`; the probe defaults to the same.
    assert "python3 -m venv" in install_sh
    probe_src = PRECHECK.read_text(encoding="utf-8")
    assert 'default="python3"' in probe_src
    assert "--isolated" not in probe_src.replace("never `--isolated`", "")
