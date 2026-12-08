#!/usr/bin/env python3
"""Walk ROADMAP's Definition of Done against real processes, on one machine.

The walkthrough has six steps and, before this script, nothing ran them together:
the unit suites mock the transport, `tests/test_mesh_inference_e2e.py` is one
process, and `scripts/verify_install.sh` stops at a node answering `/health`. This
starts a real Scheduler process and a real Node process on loopback, with a real
Zenoh session between them, and drives them the way an operator, a host and a
developer would:

    2. the node registers with measured hardware and its model list
    3. a developer gets a credential and uses the OpenAI-compatible API
    4. the request reaches the node over the mesh and tokens stream back
    5. the host reads its own requests and credits (its own credential, no
       operator token -- decision D15)
    6. the Scheduler restarts; hosts and balances survive, and serving resumes

Step 1 (the installer) is `scripts/verify_install.sh`'s job and is not repeated.

**What this does not prove**, so nobody reads a pass as more than it is: both
processes are on one machine and talk over 127.0.0.1. No second machine, no NAT, no
TLS, no real GPU. That is ROADMAP 1.5 and it stays UNVERIFIED.

By default the model daemon is `scripts/spoof_ollama.py`, so the run is hermetic.
`--ollama-url http://localhost:11434 --model llama3.2:1b` uses a real Ollama.

Exit 0 only if every step passed. Each step prints PASS or FAIL with what it saw.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

try:
    from pi_shared.locality import LocalDirectProxyHandler
except ImportError:  # outside the venv: the module is stdlib-only, so load it in place
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packages/shared/src"))
    from pi_shared.locality import LocalDirectProxyHandler

ROOT = Path(__file__).resolve().parent.parent
SPOOF_MODEL = "ci-test-model"
NODE_ID = "walkthrough-node"
# The stand-in breaks a reply half-way when the prompt carries this, and its error
# line carries the marker. tests/test_v1_walkthrough.py holds both to spoof_ollama.py.
SPOOF_FAIL_MIDWAY = "[spoof-ollama:fail-midway]"
SPOOF_FAILURE_MARKER = "/spoof/models/blob-7f3a"
# urlopen's opener, except loopback never goes through HTTP_PROXY (D21): every
# request here is to a process this script started on 127.0.0.1.
_OPENER = urllib.request.build_opener(LocalDirectProxyHandler())


class StepFailedError(Exception):
    """A walkthrough step saw something other than what the Definition of Done says."""


def free_port() -> int:
    """A loopback port nothing is listening on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> tuple[int, str]:
    """One HTTP exchange. Returns (status, text) for any status, never raises on 4xx/5xx."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", errors="replace")


def wait_for(description: str, probe: Any, timeout: float = 45.0) -> Any:
    """Poll `probe` until it returns something truthy; fail the step if it never does."""
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        try:
            last = probe()
        except (OSError, ValueError) as error:
            last = error
        else:
            if last:
                return last
        time.sleep(0.25)
    raise StepFailedError(
        f"timed out after {timeout:.0f}s waiting for {description}; last: {last!r}"
    )


def read_stream(url: str, token: str, model: str, prompt: str) -> tuple[str, bool, int]:
    """Send one streaming chat completion. Returns (text, saw_done, content_chunks)."""
    payload = {"model": model, "stream": True, "messages": [{"role": "user", "content": prompt}]}
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    text = ""
    chunks = 0
    saw_done = False
    try:
        with _OPENER.open(request, timeout=120) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if not line.startswith("data:"):
                    continue
                data = line[len("data:") :].strip()
                if data == "[DONE]":
                    saw_done = True
                    break
                frame = json.loads(data)
                if "error" in frame:
                    raise StepFailedError(f"the stream carried an error frame: {frame['error']}")
                for choice in frame.get("choices", []):
                    piece = (choice.get("delta") or {}).get("content")
                    if piece:
                        text += piece
                        chunks += 1
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise StepFailedError(f"chat completion answered {error.code}: {detail}") from error
    return text, saw_done, chunks


def check_streamed_text(text: str, saw_done: bool, model: str) -> None:
    """Step 4's judgement of what the developer received. Raises if it is not text.

    Separate from the step so tests can show it refusing each thing it exists to
    refuse; a check that has only ever passed proves nothing.
    """
    if not text.strip():
        raise StepFailedError("the stream ended with no content")
    if not saw_done:
        raise StepFailedError("the stream never sent [DONE]")
    # The model's words, not the node's wire format. Over the mesh every delta used
    # to be a raw Ollama frame, and "non-empty" passed it.
    if "data:" in text or '"done"' in text or '"response"' in text:
        raise StepFailedError(f"the streamed content is a frame, not text: {text[:120]!r}")
    if "[Error:" in text:
        raise StepFailedError(f"the stream carried an in-band error: {text[:200]!r}")
    if model == SPOOF_MODEL and not text.startswith(f"[spoof-ollama:{SPOOF_MODEL}:"):
        raise StepFailedError(f"not the stand-in's deterministic answer: {text[:120]!r}")


def read_broken_stream(url: str, token: str, model: str, prompt: str) -> dict[str, Any]:
    """Send one streaming chat completion that is expected to fail part-way.

    Returns everything the developer received: `status`, the content `text`, the
    `error` object if an error event arrived, `saw_done`, and the `raw` body.
    """
    payload = {"model": model, "stream": True, "messages": [{"role": "user", "content": prompt}]}
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    seen: dict[str, Any] = {"status": 0, "text": "", "error": None, "saw_done": False, "raw": ""}
    try:
        with _OPENER.open(request, timeout=120) as response:
            seen["status"] = response.status
            seen["raw"] = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        seen["status"] = error.code
        seen["raw"] = error.read().decode("utf-8", errors="replace")
        return seen
    for line in seen["raw"].splitlines():
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            seen["saw_done"] = True
            continue
        try:
            frame = json.loads(data)
        except json.JSONDecodeError:
            continue
        if "error" in frame:
            seen["error"] = frame["error"]
            continue
        for choice in frame.get("choices", []):
            seen["text"] += (choice.get("delta") or {}).get("content") or ""
    return seen


def check_broken_stream(*, status: int, text: str, error: Any, saw_done: bool, raw: str) -> None:
    """Judge what a developer received when the node's model died mid-reply.

    Separate from the step, like `check_streamed_text`, so tests can show it
    refusing each thing it exists to refuse.
    """
    if status != 200:
        raise StepFailedError(f"the stream answered {status}, not 200: {raw[:200]!r}")
    if not text.strip():
        raise StepFailedError("no text arrived before the failure; this is not a mid-reply break")
    if "[Error:" in text:
        raise StepFailedError(f"the failure was sent as the model's words: {text[:200]!r}")
    if not isinstance(error, dict) or not error.get("message"):
        raise StepFailedError(f"the stream did not end with an error event: {raw[-300:]!r}")
    if saw_done:
        raise StepFailedError("a broken reply ended with [DONE], as a complete one does")
    # What the model daemon said is the host's business. It is logged on the node
    # and the Scheduler and must not reach the developer.
    if SPOOF_FAILURE_MARKER in raw or SPOOF_FAILURE_MARKER in json.dumps(error):
        raise StepFailedError(f"the node's error text reached the developer: {raw[-300:]!r}")


class Walkthrough:
    """The processes, their secrets, and the six steps."""

    def __init__(
        self, workdir: Path, ollama_url: str | None, model: str, *, mesh_inference: bool = True
    ) -> None:
        self.workdir = workdir
        # False forces the Scheduler's HTTP dial to the node's /infer for every
        # request, so a check can see that path end to end, not just the mesh.
        self.mesh_inference = mesh_inference
        self.model = model
        self.ollama_url = ollama_url
        self.fleet_token = secrets.token_hex(24)
        self.operator_token = secrets.token_hex(24)
        self.node_credential = secrets.token_hex(24)
        self.scheduler_port = free_port()
        self.zenoh_port = free_port()
        self.node_port = free_port()
        self.scheduler_url = f"http://127.0.0.1:{self.scheduler_port}"
        self.node_url = f"http://127.0.0.1:{self.node_port}"
        self.processes: dict[str, subprocess.Popen[bytes]] = {}
        self.requester_token = ""
        self.credits_before_restart = 0.0

    # -- processes ---------------------------------------------------------------

    def _spawn(self, name: str, argv: list[str], env: dict[str, str]) -> None:
        log = (self.workdir / f"{name}.log").open("ab")
        base = {k: v for k, v in os.environ.items() if not k.startswith(("SCHEDULER_", "NODE_"))}
        self.processes[name] = subprocess.Popen(
            argv, cwd=self.workdir, env={**base, **env}, stdout=log, stderr=subprocess.STDOUT
        )

    def _stop(self, name: str) -> None:
        process = self.processes.pop(name, None)
        if process is None or process.poll() is not None:
            return
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    def stop_all(self) -> None:
        for name in list(self.processes):
            self._stop(name)

    def _alive(self, name: str) -> None:
        process = self.processes[name]
        if process.poll() is not None:
            tail = (self.workdir / f"{name}.log").read_text(errors="replace")[-1500:]
            raise StepFailedError(f"{name} exited with {process.returncode}:\n{tail}")

    def start_spoof_ollama(self) -> None:
        port = free_port()
        self._spawn(
            "ollama-spoof",
            [sys.executable, str(ROOT / "scripts" / "spoof_ollama.py"), "--port", str(port)],
            {},
        )
        self.ollama_url = f"http://127.0.0.1:{port}"
        wait_for(
            "the stand-in Ollama", lambda: http("GET", f"{self.ollama_url}/api/tags")[0] == 200
        )

    def make_signing_key(self) -> None:
        """A fresh RS256 pair for this run only; the Scheduler is given both by path."""
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private = self.workdir / "jwt_private_key.pem"
        descriptor = os.open(private, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
        (self.workdir / "jwt_public_key.pem").write_bytes(
            key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        )

    def start_scheduler(self) -> None:
        self._spawn(
            "scheduler",
            [
                sys.executable,
                "-m",
                "scheduler.main",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.scheduler_port),
            ],
            {
                "SCHEDULER_NETWORK_AUTH_TOKEN": self.fleet_token,
                "SCHEDULER_OPERATOR_TOKEN": self.operator_token,
                "SCHEDULER_JWT_PUBLIC_KEY_PATH": str(self.workdir / "jwt_public_key.pem"),
                "SCHEDULER_JWT_PRIVATE_KEY_PATH": str(self.workdir / "jwt_private_key.pem"),
                "SCHEDULER_DATABASE_PATH": str(self.workdir / "scheduler-state.db"),
                "SCHEDULER_ZENOH_LISTEN_ENDPOINTS": json.dumps(
                    [f"tcp/127.0.0.1:{self.zenoh_port}"]
                ),
                "SCHEDULER_ZENOH_MULTICAST_SCOUTING": "false",
                **(
                    {}
                    if self.mesh_inference
                    else {
                        "SCHEDULER_MESH_INFERENCE_ENABLED": "false",
                        "SCHEDULER_NODE_API_PORT": str(self.node_port),
                    }
                ),
            },
        )

        def healthy() -> bool:
            self._alive("scheduler")
            return http("GET", f"{self.scheduler_url}/health", timeout=2)[0] == 200

        wait_for("the Scheduler's /health", healthy)

    def start_node(self) -> None:
        assert self.ollama_url is not None
        self._spawn(
            "node",
            [
                sys.executable,
                "-m",
                "node.main",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.node_port),
            ],
            {
                "NODE_ID": NODE_ID,
                "NODE_PORT": str(self.node_port),
                "NODE_SCHEDULER_URL": self.scheduler_url,
                "NODE_FLEET_TOKEN": self.fleet_token,
                "NODE_NETWORK_AUTH_TOKEN": self.node_credential,
                "NODE_OLLAMA_HOST": self.ollama_url,
                "NODE_BOOTSTRAP_ROUTERS": json.dumps([f"tcp/127.0.0.1:{self.zenoh_port}"]),
                "NODE_ZENOH_MULTICAST_SCOUTING": "false",
                "NODE_HEARTBEAT_INTERVAL_SECONDS": "2",
            },
        )

    # -- helpers -----------------------------------------------------------------

    def operator_headers(self) -> dict[str, str]:
        return {
            "X-Network-Auth-Token": self.fleet_token,
            "X-Operator-Token": self.operator_token,
        }

    def operator_get(self, path: str) -> Any:
        status, text = http("GET", f"{self.scheduler_url}{path}", headers=self.operator_headers())
        if status != 200:
            raise StepFailedError(f"GET {path} answered {status}: {text[:300]}")
        return json.loads(text)

    def registered_node(self) -> dict[str, Any] | None:
        self._alive("scheduler")
        if "node" in self.processes:
            self._alive("node")
        status, text = http(
            "GET", f"{self.scheduler_url}/nodes/{NODE_ID}", headers=self.operator_headers()
        )
        return json.loads(text) if status == 200 else None

    def host_contribution(self) -> dict[str, Any]:
        """What the host's dashboard reads: the node's own control API, its own token."""
        status, text = http(
            "GET",
            f"{self.node_url}/api/v1/node/contribution",
            headers={"X-Network-Auth-Token": self.node_credential},
        )
        if status != 200:
            raise StepFailedError(f"the node's /contribution answered {status}: {text[:300]}")
        result: dict[str, Any] = json.loads(text)
        return result

    # -- the steps ---------------------------------------------------------------

    def step_2_registers_with_real_hardware(self) -> str:
        node = wait_for("the node to appear in the registry", self.registered_node)
        if node.get("ram_total_gb", 0) <= 0:
            raise StepFailedError(f"registered with no measured RAM: {node}")
        if self.model not in node.get("available_models", []):
            raise StepFailedError(
                f"registered without {self.model!r}; advertises {node.get('available_models')}"
            )

        def on_mesh() -> bool:
            current = self.registered_node()
            return bool(current and current.get("reachability") == "mesh")

        wait_for("the node to be reachable over the mesh", on_mesh)
        return (
            f"{NODE_ID}: {node.get('cpu_cores')} cores, {node.get('ram_total_gb')} GB RAM, "
            f"gpu={node.get('gpu')}, models={node.get('available_models')}, reachability=mesh"
        )

    def step_3_developer_gets_a_credential(self) -> str:
        status, text = http(
            "POST",
            f"{self.scheduler_url}/v1/credentials",
            headers=self.operator_headers(),
            body={"tenant_id": "walkthrough-dev", "ttl_hours": 1},
        )
        if status != 201:
            raise StepFailedError(f"POST /v1/credentials answered {status}: {text[:300]}")
        self.requester_token = json.loads(text)["token"]

        status, text = http(
            "GET",
            f"{self.scheduler_url}/v1/models",
            headers={"Authorization": f"Bearer {self.requester_token}"},
        )
        if status != 200:
            raise StepFailedError(f"GET /v1/models answered {status}: {text[:300]}")
        listed = [entry["id"] for entry in json.loads(text)["data"]]
        if self.model not in listed:
            raise StepFailedError(f"/v1/models does not list {self.model!r}: {listed}")

        status, _ = http("GET", f"{self.scheduler_url}/v1/models")
        if status not in (401, 403):
            raise StepFailedError(
                f"/v1/models answered {status} with no credential; expected a refusal"
            )

        # A model nobody serves is refused before anything is dispatched, in the
        # shape an OpenAI client reads (`error.message`), not only FastAPI's `detail`.
        status, text = http(
            "POST",
            f"{self.scheduler_url}/v1/chat/completions",
            headers={"Authorization": f"Bearer {self.requester_token}"},
            body={"model": "no-such-model", "messages": [{"role": "user", "content": "hi"}]},
        )
        refusal = json.loads(text)
        # 404 `model_not_found`, not 503: a node is registered and does not list it (D16).
        refused = refusal.get("error") or {}
        if status != 404 or refused.get("code") != "model_not_found" or not refused.get("message"):
            raise StepFailedError(f"an unknown model answered {status}: {text[:300]}")
        return (
            f"credential issued for tenant walkthrough-dev; /v1/models lists {listed}; "
            f"an unknown model is refused with error.message ({status})"
        )

    def step_4_tokens_stream_back(self, prompt: str = "Say hello in five words.") -> str:
        text, saw_done, chunks = read_stream(
            f"{self.scheduler_url}/v1/chat/completions", self.requester_token, self.model, prompt
        )
        check_streamed_text(text, saw_done, self.model)

        def metered() -> dict[str, Any] | None:
            records = self.operator_get("/usage")["records"]
            return records[0] if records else None

        record = wait_for("a usage record for the request", metered, timeout=10)
        if record["node_id"] != NODE_ID or not record["succeeded"]:
            raise StepFailedError(f"the newest usage record is not this node's success: {record}")
        return (
            f"{chunks} content chunk(s) then [DONE]: {text.strip()[:60]!r}; "
            f"served by {record['node_id']}, {record['completion_tokens']} completion tokens"
        )

    def step_5_host_sees_request_and_credits(self) -> str:
        def credited() -> dict[str, Any] | None:
            seen = self.host_contribution()
            if seen["totals"]["requests"] >= 1 and seen["credits_contributed"] > 0:
                return seen
            return None

        seen = wait_for("the host's own view to show the request and credits", credited, timeout=10)
        if not seen.get("recent"):
            raise StepFailedError(f"the host's view lists no recent requests: {seen}")
        if "tenant_id" in seen["recent"][0]:
            raise StepFailedError("the host's view names the tenant that sent the request")
        self.credits_before_restart = float(seen["credits_contributed"])

        status, _ = http(
            "GET",
            f"{self.scheduler_url}/nodes/{NODE_ID}/contribution",
            headers={"X-Network-Auth-Token": self.fleet_token, "X-Node-Credential": "wrong"},
        )
        if status != 403:
            raise StepFailedError(f"a wrong node credential read the contribution: HTTP {status}")
        return (
            f"node control API reports {int(seen['totals']['requests'])} request(s), "
            f"{seen['credits_contributed']:.6f} credits, read with the node's own credential"
        )

    def step_a_broken_reply_is_an_error_and_credits_nobody(self) -> str:
        """Not one of the six: the same path as step 4, with the model dying half-way."""
        before = self.operator_get("/usage")["records"]
        credits_before = float(self.host_contribution()["credits_contributed"])

        seen = read_broken_stream(
            f"{self.scheduler_url}/v1/chat/completions",
            self.requester_token,
            self.model,
            f"Tell me a story. {SPOOF_FAIL_MIDWAY}",
        )
        check_broken_stream(**seen)

        def metered() -> dict[str, Any] | None:
            records = self.operator_get("/usage")["records"]
            return records[0] if len(records) > len(before) else None

        record = wait_for("a usage record for the broken request", metered, timeout=10)
        if record["node_id"] != NODE_ID or record["succeeded"]:
            raise StepFailedError(f"the broken request was not metered as a failure: {record}")
        credits_after = float(self.host_contribution()["credits_contributed"])
        if credits_after != credits_before:
            raise StepFailedError(
                f"a failed request moved the host's credits: {credits_before} -> {credits_after}"
            )
        return (
            f"{len(seen['text'])} chars, then an error event ({seen['error']['message']!r}), "
            f"no [DONE]; metered as failed; credits unchanged at {credits_after:.6f}"
        )

    def step_6_restart_preserves_hosts_and_balances(self) -> str:
        self._stop("scheduler")
        self.start_scheduler()

        # Read immediately: the registry must come back from disk, not from the node
        # re-registering. A node that re-registers answers 409 on an existing record.
        node = self.registered_node()
        if node is None:
            raise StepFailedError("the node was not in the registry after the restart")
        account = self.operator_get(f"/nodes/{NODE_ID}/usage")
        after = float(account["credits_contributed"])
        if after < self.credits_before_restart or after <= 0:
            raise StepFailedError(
                f"balance did not survive: {self.credits_before_restart} before, {after} after"
            )

        def serves_again() -> str | None:
            current = self.registered_node()
            if not current or current.get("reachability") != "mesh":
                return None
            return "mesh"

        wait_for("the node to rejoin the mesh after the restart", serves_again, timeout=60)
        text, saw_done, _ = read_stream(
            f"{self.scheduler_url}/v1/chat/completions",
            self.requester_token,
            self.model,
            "Say goodbye in five words.",
        )
        if not text.strip() or not saw_done:
            raise StepFailedError("no completion after the restart")
        return (
            f"registry kept {NODE_ID}; balance {self.credits_before_restart:.6f} -> {after:.6f}; "
            "a request served after the restart with the same credential"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--ollama-url",
        help="a real Ollama to serve from. Default: start scripts/spoof_ollama.py",
    )
    parser.add_argument(
        "--model", help=f"model to request. Default: {SPOOF_MODEL} (the stand-in's model)"
    )
    parser.add_argument("--keep", action="store_true", help="keep the scratch directory and logs")
    args = parser.parse_args()
    if args.ollama_url and not args.model:
        parser.error("--ollama-url needs --model, a model that Ollama has pulled")

    workdir = Path(tempfile.mkdtemp(prefix="pi-walkthrough-"))
    walk = Walkthrough(workdir, args.ollama_url, args.model or SPOOF_MODEL)
    backend = "real Ollama" if args.ollama_url else "stand-in Ollama (scripts/spoof_ollama.py)"
    print(f"Walkthrough on loopback, model daemon: {backend}. Scratch: {workdir}")

    steps = [
        ("2. node registers with measured hardware", walk.step_2_registers_with_real_hardware),
        ("3. developer obtains a credential", walk.step_3_developer_gets_a_credential),
        ("4. request reaches the node, tokens stream back", walk.step_4_tokens_stream_back),
        ("5. host sees the request and credits", walk.step_5_host_sees_request_and_credits),
        (
            "+  a reply that breaks part-way is an error, and credits nobody",
            walk.step_a_broken_reply_is_an_error_and_credits_nobody,
        ),
        (
            "6. restart preserves hosts and balances",
            walk.step_6_restart_preserves_hosts_and_balances,
        ),
    ]
    failed = False
    try:
        walk.make_signing_key()
        if walk.ollama_url is None:
            walk.start_spoof_ollama()
        walk.start_scheduler()
        walk.start_node()
        for title, step in steps:
            if title.startswith("+") and args.ollama_url:
                # Only the stand-in can be told to break a reply half-way.
                print(f"SKIP  {title}\n      needs the stand-in Ollama; not run against a real one")
                continue
            try:
                print(f"PASS  {title}\n      {step()}")
            except StepFailedError as error:
                failed = True
                print(f"FAIL  {title}\n      {error}")
                break
    except StepFailedError as error:
        failed = True
        print(f"FAIL  setup\n      {error}")
    finally:
        walk.stop_all()
        if failed or args.keep:
            print(f"Logs kept in {workdir}")
        else:
            with contextlib.suppress(OSError):
                for path in workdir.iterdir():
                    path.unlink()
                workdir.rmdir()

    print("NOT PROVEN HERE: a second machine, a NAT boundary, TLS, a real GPU (ROADMAP 1.5).")
    print("WALKTHROUGH: FAIL" if failed else "WALKTHROUGH: PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
