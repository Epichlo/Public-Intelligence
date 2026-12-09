#!/usr/bin/env python3
"""A node behind a real NAT serves a developer's request: ROADMAP 1.5, decision D24.

On 2026-08-11 a second machine served a request over the mesh, but no NAT was crossed:
both machines sat on adjacent private subnets. This builds the NAT. Linux network
namespaces give three networks joined by veth pairs:

    developer (this namespace) --- public: Scheduler + Zenoh router  10.99.0.1
                                      |
                                    nat: MASQUERADE, inbound only for replies
                                      |
                                   home: Node + stand-in Ollama      192.168.77.2

Then it runs real processes, the same ones `scripts/verify_walkthrough.py` runs on
loopback, and checks four things:

    boundary  home -> public arrives from the NAT's address; public -> home fails,
              even with a route, so it is the NAT that stops it
    register  the node registers from behind the NAT and is reachable over the mesh
    served    a non-streamed and a streamed completion return the model's text, and
              the Scheduler dispatched both over the mesh, never over HTTP
    control   with mesh inference off, the Scheduler must dial the node over HTTP,
              and that request must NOT be served. If it is, the NAT was not real.

**What this does not prove** (D24): this is the kernel's NAT, not an ISP's.
Carrier-grade or symmetric NAT, UDP, MTU, and real latency and loss are not
exercised. The upstream side is private, because D12 allows plain HTTP only to a
local address; a public upstream needs TLS (ROADMAP N3).

Needs Linux, root, `ip` and `iptables`. Without them it prints why and exits 3,
which the gate records as UNVERIFIED. Exit 0 only if every check passed.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Run as root by the gate in CI: compiled files written now would be root-owned in
# the checkout. The Pi processes get PYTHONDONTWRITEBYTECODE for the same reason.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_walkthrough as walkthrough  # noqa: E402 -- needs the path above
from verify_walkthrough import (  # noqa: E402
    NODE_ID,
    SPOOF_MODEL,
    StepFailedError,
    Walkthrough,
    check_streamed_text,
    http,
    read_stream,
    wait_for,
)

__all__ = ["StepFailedError"]

EXIT_CANNOT_RUN = 3

SCHEDULER_ADDRESS = "10.99.0.1"
NAT_OUTSIDE = "10.99.0.2"
UPSTREAM_PREFIX = 24
NAT_INSIDE = "192.168.77.1"
NODE_ADDRESS = "192.168.77.2"
HOME_SUBNET = "192.168.77.0/24"
HOME_PREFIX = 24
DEV_ROOT = "10.98.0.1"
DEV_PUBLIC = "10.98.0.2"
DEV_PREFIX = 30

SCHEDULER_PORT = 8000
ZENOH_PORT = 7447
NODE_PORT = 8100
OLLAMA_PORT = 11434
BOUNDARY_PORT = 9100

# Every proxy variable: nothing in these namespaces can reach a proxy, and the
# developer's requests to 10.99.0.1 are not loopback, so D21's bypass does not cover
# them.
_PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")


@dataclass(frozen=True)
class Topology:
    """The names one run uses. Unique per run, so two runs never share a namespace."""

    run_id: str

    @classmethod
    def for_run(cls, run_id: str) -> Topology:
        return cls(run_id)

    @property
    def ns_public(self) -> str:
        return f"pi-{self.run_id}-pub"

    @property
    def ns_nat(self) -> str:
        return f"pi-{self.run_id}-nat"

    @property
    def ns_home(self) -> str:
        return f"pi-{self.run_id}-home"

    def _veth(self, tag: str) -> str:
        return f"pi{self.run_id}{tag}"  # 8 characters; the kernel allows 15

    def namespaces(self) -> list[str]:
        return [self.ns_public, self.ns_nat, self.ns_home]

    def root_links(self) -> list[str]:
        return [self._veth("d0")]

    def veth_names(self) -> list[str]:
        return [self._veth(t) for t in ("d0", "d1", "u0", "u1", "h0", "h1")]

    def scheduler_url(self) -> str:
        return f"http://{SCHEDULER_ADDRESS}:{SCHEDULER_PORT}"

    def setup_commands(self) -> list[list[str]]:
        d0, d1, u0, u1, h0, h1 = self.veth_names()
        pub, nat, home = self.ns_public, self.ns_nat, self.ns_home

        def in_ns(ns: str, *argv: str) -> list[str]:
            return ["ip", "netns", "exec", ns, *argv]

        return [
            *(["ip", "netns", "add", ns] for ns in self.namespaces()),
            # The developer's link: this namespace <-> public.
            ["ip", "link", "add", d0, "type", "veth", "peer", "name", d1],
            ["ip", "link", "set", d1, "netns", pub],
            # Upstream: public <-> the NAT's outside.
            ["ip", "link", "add", u0, "type", "veth", "peer", "name", u1],
            ["ip", "link", "set", u0, "netns", pub],
            ["ip", "link", "set", u1, "netns", nat],
            # Home: the NAT's inside <-> home.
            ["ip", "link", "add", h0, "type", "veth", "peer", "name", h1],
            ["ip", "link", "set", h0, "netns", nat],
            ["ip", "link", "set", h1, "netns", home],
            ["ip", "addr", "add", f"{DEV_ROOT}/{DEV_PREFIX}", "dev", d0],
            ["ip", "link", "set", d0, "up"],
            # A host route only: this namespace reaches the Scheduler, nothing else.
            ["ip", "route", "add", f"{SCHEDULER_ADDRESS}/32", "via", DEV_PUBLIC, "dev", d0],
            ["ip", "-n", pub, "addr", "add", f"{DEV_PUBLIC}/{DEV_PREFIX}", "dev", d1],
            ["ip", "-n", pub, "addr", "add", f"{SCHEDULER_ADDRESS}/{UPSTREAM_PREFIX}", "dev", u0],
            ["ip", "-n", nat, "addr", "add", f"{NAT_OUTSIDE}/{UPSTREAM_PREFIX}", "dev", u1],
            ["ip", "-n", nat, "addr", "add", f"{NAT_INSIDE}/{HOME_PREFIX}", "dev", h0],
            ["ip", "-n", home, "addr", "add", f"{NODE_ADDRESS}/{HOME_PREFIX}", "dev", h1],
            *(["ip", "-n", ns, "link", "set", "lo", "up"] for ns in self.namespaces()),
            ["ip", "-n", pub, "link", "set", d1, "up"],
            ["ip", "-n", pub, "link", "set", u0, "up"],
            ["ip", "-n", nat, "link", "set", u1, "up"],
            ["ip", "-n", nat, "link", "set", h0, "up"],
            ["ip", "-n", home, "link", "set", h1, "up"],
            ["ip", "-n", home, "route", "add", "default", "via", NAT_INSIDE],
            # Public CAN route to home. So when public -> home fails, it is the NAT's
            # filter that stopped it, not a missing route.
            ["ip", "-n", pub, "route", "add", HOME_SUBNET, "via", NAT_OUTSIDE],
            in_ns(nat, "sysctl", "-qw", "net.ipv4.ip_forward=1"),
            in_ns(nat, "iptables", "-t", "nat", "-A", "POSTROUTING", "-o", u1, "-j", "MASQUERADE"),
            # First match wins: replies to connections home opened are let in...
            in_ns(
                nat,
                "iptables",
                "-A",
                "FORWARD",
                "-i",
                u1,
                "-o",
                h0,
                "-m",
                "conntrack",
                "--ctstate",
                "ESTABLISHED,RELATED",
                "-j",
                "ACCEPT",
            ),
            # ...and nothing else is. This is what makes home undialable.
            in_ns(nat, "iptables", "-A", "FORWARD", "-i", u1, "-o", h0, "-j", "DROP"),
        ]

    def teardown_commands(self) -> list[list[str]]:
        """Deleting a namespace deletes the veths inside it; the root end goes by name."""
        return [
            *(["ip", "netns", "del", ns] for ns in self.namespaces()),
            *(["ip", "link", "del", link] for link in self.root_links()),
        ]


def capability_problem(platform: str, euid: int, have: Callable[[str], bool]) -> str | None:
    """Why this cannot run here, or None. Every answer becomes exit 3, never a pass."""
    if platform != "linux":
        return f"network namespaces are Linux-only (this is {platform})"
    if euid != 0:
        return "needs root to create network namespaces and iptables rules"
    for tool in ("ip", "iptables"):
        if not have(tool):
            return f"no `{tool}` on PATH"
    return None


def check_boundary(*, outbound_peer: str | None, inbound_connected: bool) -> None:
    """D24 (2): the NAT is measured before anything relies on it."""
    if outbound_peer is None:
        raise StepFailedError("no outbound connection from home reached public")
    if outbound_peer != NAT_OUTSIDE:
        raise StepFailedError(
            f"public saw home's connection come from {outbound_peer}, not the NAT's "
            f"{NAT_OUTSIDE}: the address was not translated"
        )
    if inbound_connected:
        raise StepFailedError(
            f"a connection from public reached home at {NODE_ADDRESS}: nothing stops inbound"
        )


def check_control(status: int, text: str) -> None:
    """D24 (3): with mesh inference off, the request must not be served."""
    if status == 200 or "[spoof-ollama:" in text:
        raise StepFailedError(
            f"the Scheduler reached the node over HTTP across the NAT (HTTP {status}): "
            f"the NAT was not real, so nothing this run showed counts. {text[:200]!r}"
        )


_MESH_EVENT = re.compile(r"\bnode_dispatch_mesh(_stream)?\b")
# `node_dispatch_http` is logged only after a dial succeeds; a failed one is
# `node_infer_request_failed`. Both are the HTTP path.
_HTTP_EVENT = re.compile(r"\bnode_dispatch_http(_stream)?\b|\bnode_infer_request_failed\b")


def check_control_dialled(log: str) -> None:
    """The control's failure counts only if the Scheduler really tried the node's address."""
    for line in log.splitlines():
        if _HTTP_EVENT.search(line) and f"//{NODE_ADDRESS}:" in line:
            return
        if re.search(r"\bnode_dispatch_http(_stream)?\b", line):
            return
    raise StepFailedError(
        f"the request failed without an HTTP dial to {NODE_ADDRESS} being attempted, "
        "so the failure says nothing about the NAT"
    )


def check_dispatch_log(log: str) -> None:
    """The served requests went over the mesh, and nothing fell back to an HTTP dial."""
    if _HTTP_EVENT.search(log):
        raise StepFailedError("the Scheduler dispatched over HTTP, not the mesh")
    if not _MESH_EVENT.search(log):
        raise StepFailedError("the Scheduler's log shows no mesh dispatch")


# -- running it -----------------------------------------------------------------


def _run(argv: list[str]) -> None:
    result = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=30)
    if result.returncode != 0:
        raise StepFailedError(f"`{' '.join(argv)}` exited {result.returncode}: {result.stderr}")


_LISTEN_ONCE = """
import socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind((sys.argv[1], int(sys.argv[2]))); s.listen(); s.settimeout(float(sys.argv[3]))
print("listening", flush=True)
try:
    conn, peer = s.accept()
    print(peer[0], flush=True)
    conn.close()
except OSError:
    print("none", flush=True)
"""

_CONNECT = """
import socket, sys
try:
    socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=3).close()
    print("connected")
except OSError as error:
    print(type(error).__name__)
"""


def _listen_once(ns: str, address: str, wait: float) -> subprocess.Popen[str]:
    listener = subprocess.Popen(
        [
            "ip",
            "netns",
            "exec",
            ns,
            sys.executable,
            "-I",
            "-c",
            _LISTEN_ONCE,
            address,
            str(BOUNDARY_PORT),
            str(wait),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert listener.stdout is not None
    if listener.stdout.readline().strip() != "listening":
        listener.kill()
        raise StepFailedError(f"could not listen on {address} in {ns}")
    return listener


def _connect(ns: str, address: str, port: int = BOUNDARY_PORT) -> str:
    """Try one TCP connection from `ns`: "connected", or the error's type name."""
    probe = subprocess.run(
        ["ip", "netns", "exec", ns, sys.executable, "-I", "-c", _CONNECT, address, str(port)],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    return probe.stdout.strip()


def measure_boundary(topo: Topology) -> str:
    listener = _listen_once(topo.ns_public, SCHEDULER_ADDRESS, wait=10)
    _connect(topo.ns_home, SCHEDULER_ADDRESS)
    out, _ = listener.communicate(timeout=15)
    peer = out.strip() or None
    outbound_peer = None if peer in (None, "none") else peer

    listener = _listen_once(topo.ns_home, NODE_ADDRESS, wait=6)
    inbound = _connect(topo.ns_public, NODE_ADDRESS)
    listener.communicate(timeout=15)
    check_boundary(outbound_peer=outbound_peer, inbound_connected=inbound == "connected")
    return (
        f"home -> public arrives from {outbound_peer} (the NAT); "
        f"public -> {NODE_ADDRESS} with a route: {inbound}"
    )


class NatWalkthrough(Walkthrough):
    """The walkthrough's processes, each started in its namespace."""

    def __init__(self, workdir: Path, topo: Topology, *, mesh_inference: bool) -> None:
        super().__init__(workdir, None, SPOOF_MODEL, mesh_inference=mesh_inference)
        self.topo = topo
        self.scheduler_url = topo.scheduler_url()
        self.ollama_url = f"http://127.0.0.1:{OLLAMA_PORT}"  # in home's own loopback
        self.node_port = NODE_PORT
        self._where = {
            "ollama-spoof": topo.ns_home,
            "node": topo.ns_home,
            "scheduler": topo.ns_public,
        }

    def _spawn(self, name: str, argv: list[str], env: dict[str, str]) -> None:
        prefix = ["ip", "netns", "exec", self._where[name]]
        super()._spawn(name, [*prefix, *argv], {**env, "PYTHONDONTWRITEBYTECODE": "1"})

    def start_spoof_ollama(self) -> None:
        self._spawn(
            "ollama-spoof",
            [
                sys.executable,
                str(walkthrough.ROOT / "scripts" / "spoof_ollama.py"),
                "--port",
                str(OLLAMA_PORT),
            ],
            {},
        )

        def answering() -> bool:
            self._alive("ollama-spoof")
            return _connect(self.topo.ns_home, "127.0.0.1", OLLAMA_PORT) == "connected"

        wait_for("the stand-in Ollama in home", answering)

    def start_scheduler(self) -> None:
        self._spawn(
            "scheduler",
            [
                sys.executable,
                "-m",
                "scheduler.main",
                "--host",
                "0.0.0.0",
                "--port",
                str(SCHEDULER_PORT),
            ],
            {
                "SCHEDULER_NETWORK_AUTH_TOKEN": self.fleet_token,
                "SCHEDULER_OPERATOR_TOKEN": self.operator_token,
                "SCHEDULER_JWT_PUBLIC_KEY_PATH": str(self.workdir / "jwt_public_key.pem"),
                "SCHEDULER_JWT_PRIVATE_KEY_PATH": str(self.workdir / "jwt_private_key.pem"),
                "SCHEDULER_DATABASE_PATH": str(self.workdir / "scheduler-state.db"),
                "SCHEDULER_ZENOH_LISTEN_ENDPOINTS": json.dumps(
                    [f"tcp/{SCHEDULER_ADDRESS}:{ZENOH_PORT}"]
                ),
                "SCHEDULER_ZENOH_MULTICAST_SCOUTING": "false",
                "SCHEDULER_MESH_INFERENCE_ENABLED": "true" if self.mesh_inference else "false",
                "SCHEDULER_NODE_API_PORT": str(NODE_PORT),
            },
        )

        def healthy() -> bool:
            self._alive("scheduler")
            return http("GET", f"{self.scheduler_url}/health", timeout=2)[0] == 200

        wait_for("the Scheduler's /health from the developer's side", healthy)

    def start_node(self) -> None:
        self._spawn(
            "node",
            [sys.executable, "-m", "node.main", "--host", "0.0.0.0", "--port", str(NODE_PORT)],
            {
                "NODE_ID": NODE_ID,
                "NODE_PORT": str(NODE_PORT),
                # The address the node really has, behind the NAT: what a host at
                # home would advertise, and what the control's HTTP dial will try.
                "NODE_HOSTNAME": NODE_ADDRESS,
                "NODE_SCHEDULER_URL": f"http://{SCHEDULER_ADDRESS}:{SCHEDULER_PORT}",
                "NODE_FLEET_TOKEN": self.fleet_token,
                "NODE_NETWORK_AUTH_TOKEN": self.node_credential,
                "NODE_OLLAMA_HOST": self.ollama_url or "",
                "NODE_BOOTSTRAP_ROUTERS": json.dumps([f"tcp/{SCHEDULER_ADDRESS}:{ZENOH_PORT}"]),
                "NODE_ZENOH_MULTICAST_SCOUTING": "false",
                "NODE_HEARTBEAT_INTERVAL_SECONDS": "2",
            },
        )

    def scheduler_log(self) -> str:
        return (self.workdir / "scheduler.log").read_text(errors="replace")

    def node_listens_inside_home(self) -> bool:
        return _connect(self.topo.ns_home, NODE_ADDRESS, NODE_PORT) == "connected"

    def credential(self) -> str:
        status, text = http(
            "POST",
            f"{self.scheduler_url}/v1/credentials",
            headers=self.operator_headers(),
            body={"tenant_id": "nat-dev", "ttl_hours": 1},
        )
        if status != 201:
            raise StepFailedError(f"POST /v1/credentials answered {status}: {text[:300]}")
        token: str = json.loads(text)["token"]
        self.requester_token = token
        return token

    def complete(self, prompt: str, timeout: float = 120) -> tuple[int, str]:
        return http(
            "POST",
            f"{self.scheduler_url}/v1/chat/completions",
            headers={"Authorization": f"Bearer {self.requester_token}"},
            body={"model": self.model, "messages": [{"role": "user", "content": prompt}]},
            timeout=timeout,
        )


def step_register(walk: NatWalkthrough) -> str:
    seen = walk.step_2_registers_with_real_hardware()
    node = walk.registered_node() or {}
    if node.get("ip_address") != NODE_ADDRESS:
        raise StepFailedError(f"registered with {node.get('ip_address')}, not {NODE_ADDRESS}")
    return f"{seen}; advertises {NODE_ADDRESS}, behind the NAT"


def step_served(walk: NatWalkthrough) -> str:
    walk.credential()
    status, text = walk.complete("Say hello in five words.")
    if status != 200:
        raise StepFailedError(f"a completion across the NAT answered {status}: {text[:300]}")
    content = json.loads(text)["choices"][0]["message"]["content"]
    if not content.startswith(f"[spoof-ollama:{SPOOF_MODEL}:"):
        raise StepFailedError(f"not the stand-in's answer: {content[:120]!r}")
    streamed, saw_done, chunks = read_stream(
        f"{walk.scheduler_url}/v1/chat/completions",
        walk.requester_token,
        walk.model,
        "Say goodbye in five words.",
    )
    check_streamed_text(streamed, saw_done, walk.model)
    check_dispatch_log(walk.scheduler_log())
    return (
        f"non-streamed: {content[:50]!r}; streamed: {chunks} chunk(s) then [DONE]; "
        "both dispatched over the mesh, no HTTP dial"
    )


def step_control(walk: NatWalkthrough) -> str:
    wait_for("the node to register with mesh inference off", walk.registered_node)
    # The node is listening: a failed dial below is the NAT, not an absent server.
    if not walk.node_listens_inside_home():
        raise StepFailedError(f"the node's API does not answer even inside home at {NODE_ADDRESS}")
    walk.credential()
    status, text = walk.complete("Say hello in five words.", timeout=150)
    check_control(status, text)
    check_control_dialled(walk.scheduler_log())
    return f"the Scheduler dialled {NODE_ADDRESS}:{NODE_PORT} over HTTP and was refused ({status})"


@contextlib.contextmanager
def _built(topo: Topology) -> Iterator[None]:
    try:
        for argv in topo.setup_commands():
            _run(argv)
        yield
    finally:
        for argv in topo.teardown_commands():
            subprocess.run(argv, capture_output=True, check=False, timeout=30)


def _strip_proxies() -> None:
    for name in _PROXY_VARS:
        os.environ.pop(name, None)
        os.environ.pop(name.lower(), None)
    # The walkthrough's opener was built at import, when the proxies were still set.
    walkthrough._OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _raise_on_term(signum: int, _frame: Any) -> None:
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--keep", action="store_true", help="keep the scratch directory and logs")
    args = parser.parse_args(argv)

    euid = getattr(os, "geteuid", lambda: -1)()
    problem = capability_problem(sys.platform, euid, lambda tool: shutil.which(tool) is not None)
    if problem is not None:
        print(f"CANNOT RUN: {problem}")
        print("NAT TRAVERSAL: UNVERIFIED")
        return EXIT_CANNOT_RUN

    _strip_proxies()
    signal.signal(signal.SIGTERM, _raise_on_term)
    topo = Topology.for_run(secrets.token_hex(2))
    workdir = Path(tempfile.mkdtemp(prefix="pi-nat-"))
    print(f"NAT traversal in namespaces {', '.join(topo.namespaces())}. Scratch: {workdir}")

    failed = False
    walks: list[NatWalkthrough] = []

    def attempt(title: str, step: Callable[[], str]) -> bool:
        nonlocal failed
        try:
            print(f"PASS  {title}\n      {step()}", flush=True)
            return True
        except StepFailedError as error:
            failed = True
            print(f"FAIL  {title}\n      {error}", flush=True)
            return False

    try:
        with _built(topo):
            if attempt(
                "boundary: the NAT translates outbound and stops inbound",
                lambda: measure_boundary(topo),
            ):
                served = NatWalkthrough(workdir / "served", topo, mesh_inference=True)
                walks.append(served)
                served.workdir.mkdir()
                ok = attempt(
                    "setup: Scheduler in public, Node and Ollama in home", lambda: _start(served)
                )
                ok = ok and attempt(
                    "register: the node registers from behind the NAT",
                    lambda: step_register(served),
                )
                ok = ok and attempt(
                    "served: a request crosses the NAT over the mesh", lambda: step_served(served)
                )
                served.stop_all()
                if ok:
                    control = NatWalkthrough(workdir / "control", topo, mesh_inference=False)
                    walks.append(control)
                    control.workdir.mkdir()
                    ok = attempt(
                        "setup: the same, with mesh inference off", lambda: _start(control)
                    )
                    ok and attempt(
                        "control: an HTTP dial cannot cross the NAT", lambda: step_control(control)
                    )
    except StepFailedError as error:
        # Building the topology failed (`_built`); every step above catches its own.
        failed = True
        print(f"FAIL  topology: could not build the namespaces and the NAT\n      {error}")
    finally:
        for walk in walks:
            walk.stop_all()
        if failed or args.keep:
            print(f"Logs kept in {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)

    print("NOT PROVEN HERE: an ISP's NAT, carrier-grade or symmetric NAT, TLS (D24).")
    print("NAT TRAVERSAL: FAIL" if failed else "NAT TRAVERSAL: PASS")
    return 1 if failed else 0


def _start(walk: NatWalkthrough) -> str:
    walk.make_signing_key()
    walk.start_spoof_ollama()
    walk.start_scheduler()
    walk.start_node()
    return f"Scheduler at {walk.scheduler_url}; Node at {NODE_ADDRESS}:{NODE_PORT} behind the NAT"


if __name__ == "__main__":
    sys.exit(main())
