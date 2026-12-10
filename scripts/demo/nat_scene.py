#!/usr/bin/env python3
"""The video's NAT scene: a real model, served from behind a NAT, over the mesh.

The same topology and processes as `scripts/verify_nat.py` (Linux network
namespaces, iptables MASQUERADE, a DROP rule for anything inbound), with a real
`ollama serve` in the home namespace instead of the stand-in. It prints what it
does for a viewer rather than a log, and it fails exactly where the check would:
the boundary is measured, the dispatch is read from the Scheduler's own log.

The NAT is simulated. The scene says so on screen. Needs root, `ip` and `iptables`.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import verify_nat  # noqa: E402
import verify_walkthrough  # noqa: E402
from verify_nat import (  # noqa: E402
    NAT_INSIDE,
    NAT_OUTSIDE,
    NODE_ADDRESS,
    OLLAMA_PORT,
    SCHEDULER_ADDRESS,
    NatWalkthrough,
    Topology,
    _built,
    _connect,
    _strip_proxies,
    check_dispatch_log,
    measure_boundary,
)
from verify_walkthrough import wait_for  # noqa: E402

DEMO_NODE_ID = "home-host"
OLLAMA_BIN = os.environ.get("DEMO_OLLAMA_BIN", "/home/user/ollama/ollama/ollama")
MODEL = os.environ.get("DEMO_MODEL", "llama3.2:1b")
PROMPT = "Write a two-line poem about a computer that lives behind a home router."

AMBER = "\033[38;2;232;122;42m"
DIM = "\033[2m"
BOLD = "\033[1m"
GREEN = "\033[38;2;110;200;120m"
RESET = "\033[0m"


def say(text: str = "") -> None:
    print(text, flush=True)


#: Seconds to pause before each step, so a viewer can read the last one. The
#: recording shows these pauses as they happened; nothing is sped up to hide them.
PACE = float(os.environ.get("DEMO_PACE", "0"))


def step(text: str) -> None:
    time.sleep(PACE)
    say(f"{AMBER}▸{RESET} {BOLD}{text}{RESET}")


def detail(text: str) -> None:
    say(f"  {DIM}{text}{RESET}")


class RealModelNat(NatWalkthrough):
    """verify_nat's walkthrough, with a real Ollama in home instead of the stand-in."""

    def __init__(self, workdir: Path, topo: Topology) -> None:
        super().__init__(workdir, topo, mesh_inference=True)
        self.model = MODEL
        self._where["ollama"] = topo.ns_home

    def start_ollama(self) -> None:
        self._spawn(
            "ollama",
            [OLLAMA_BIN, "serve"],
            {
                "OLLAMA_HOST": f"127.0.0.1:{OLLAMA_PORT}",
                "OLLAMA_MODELS": os.environ.get("OLLAMA_MODELS", "/root/.ollama/models"),
                "HOME": "/root",
            },
        )

        def answering() -> bool:
            self._alive("ollama")
            return _connect(self.topo.ns_home, "127.0.0.1", OLLAMA_PORT) == "connected"

        wait_for("Ollama in home", answering, timeout=60)
        body = json.dumps(
            {
                "model": MODEL,
                "prompt": "hi",
                "stream": False,
                "keep_alive": "1h",
                "options": {"num_predict": 1},
            }
        )
        subprocess.run(
            [
                "ip",
                "netns",
                "exec",
                self.topo.ns_home,
                "curl",
                "-sf",
                "-m",
                "300",
                f"http://127.0.0.1:{OLLAMA_PORT}/api/generate",
                "-d",
                body,
            ],
            check=True,
            capture_output=True,
        )


def stream(walk: RealModelNat, prompt: str) -> int:
    """One streamed completion from the developer's side; prints tokens as they arrive."""
    request = urllib.request.Request(
        f"{walk.scheduler_url}/v1/chat/completions",
        data=json.dumps(
            {
                "model": walk.model,
                "stream": True,
                "max_tokens": 80,
                "messages": [{"role": "user", "content": prompt}],
            }
        ).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {walk.requester_token}",
            "Content-Type": "application/json",
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    chunks = 0
    sys.stdout.write("  ")
    with opener.open(request, timeout=180) as response:
        for raw in response:
            line = raw.decode().strip()
            if not line.startswith("data:") or line == "data: [DONE]":
                continue
            delta = json.loads(line[5:])["choices"][0].get("delta", {}).get("content")
            if delta:
                chunks += 1
                sys.stdout.write(delta.replace("\n", "\n  "))
                sys.stdout.flush()
    say()
    return chunks


def main() -> int:
    if os.geteuid() != 0 or not shutil.which("ip") or not shutil.which("iptables"):
        say("needs root, ip and iptables")
        return 3
    _strip_proxies()
    verify_walkthrough.NODE_ID = DEMO_NODE_ID
    vars(verify_nat)["NODE_ID"] = DEMO_NODE_ID  # read by verify_nat at call time
    topo = Topology.for_run(secrets.token_hex(2))
    workdir = Path(tempfile.mkdtemp(prefix="pi-nat-demo-"))
    walk = RealModelNat(workdir, topo)

    say(f"{DIM}# simulated NAT: Linux network namespaces + iptables MASQUERADE{RESET}")
    step("Building three networks")
    detail(f"public   {SCHEDULER_ADDRESS:<15}  the Scheduler (the 'cloud')")
    detail(f"router   {NAT_OUTSIDE} ⇄ {NAT_INSIDE}  NAT: masquerade out, drop new inbound")
    detail(f"home     {NODE_ADDRESS:<15}  a host's machine: Node + Ollama ({MODEL})")
    failed = False
    try:
        with _built(topo):
            step("Measuring the boundary")
            result = measure_boundary(topo)
            out, _, inbound = result.partition("; ")
            detail(out.replace(" -> ", " → ") + "  (outbound works, translated)")
            verdict = inbound.rpartition(": ")[2]
            detail(
                f"public → {NODE_ADDRESS}: {verdict}  (inbound is dropped, though a route exists)"
            )
            step("Starting the Scheduler in public, Ollama and the Node in home")
            walk.make_signing_key()
            walk.start_scheduler()
            walk.start_ollama()
            walk.start_node()
            node = wait_for(
                "the node on the mesh",
                lambda: (n := walk.registered_node()) and n.get("reachability") == "mesh" and n,
                timeout=90,
            )
            detail(
                f"{DEMO_NODE_ID} registered: {node.get('cpu_cores')} cores, "
                f"{node.get('ram_total_gb')} GB RAM, models {node.get('available_models')}"
            )
            detail(
                f"advertised address {node.get('ip_address')}, reachability: "
                f"{GREEN}{node.get('reachability')}{RESET}"
            )
            step(f"A developer calls the gateway at {SCHEDULER_ADDRESS}:8000")
            walk.credential()
            detail(f'POST /v1/chat/completions  "{PROMPT}"')
            started = time.monotonic()
            chunks = stream(walk, PROMPT)
            detail(f"{chunks} tokens streamed in {time.monotonic() - started:.1f}s")
            step("How did it get there?")
            log = walk.scheduler_log()
            check_dispatch_log(log)
            event = re.search(r"node_dispatch_mesh\w*", log)
            detail(
                f"Scheduler log: {event.group(0) if event else '?'} — over the Zenoh "
                "session the node opened outward"
            )
            detail("no HTTP dial to 192.168.77.2: the NAT would have dropped it")
            time.sleep(PACE)
            say(f"{GREEN}✓ served from behind a NAT, with no port forwarding{RESET}")
    except Exception as error:  # a scene prints its failure and exits 1
        failed = True
        say(f"FAILED: {error}")
    finally:
        walk.stop_all()
        if failed:
            say(f"logs in {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
