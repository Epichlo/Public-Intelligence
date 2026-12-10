#!/usr/bin/env python3
"""Stand up the real system for a demo: Scheduler, Node, dashboard, real Ollama.

The same processes `scripts/verify_browser.py` checks, started the same way, with
one difference: the model daemon is a real Ollama serving a real model, never the
stand-in. Nothing here is mocked, so a recording of it shows the software as it is.

    .venv/bin/python scripts/demo/stack.py --model llama3.2:1b --state stack.json

It warms the model first, because on a slow CPU loading a model takes longer than
the Scheduler's first-reply window over the mesh
(`SCHEDULER_MESH_INFERENCE_FIRST_REPLY_TIMEOUT`, 5 s by default) and the first
request would fail. That is a real limitation, listed in the README; a host serving
in earnest keeps its models loaded, which is what the warm-up does.

When everything answers it writes the addresses and credentials to `--state` (mode
600) and keeps running until interrupted. SIGUSR1 stops the Scheduler and starts it
again with the same configuration and database, which is what the restart scene shows. `--state` is for the other demo scripts
on this machine only: it holds the run's tokens, which die with the run.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import verify_walkthrough  # noqa: E402
from verify_browser import BrowserWalkthrough  # noqa: E402
from verify_walkthrough import StepFailedError, http, wait_for  # noqa: E402

#: The host's name as the dashboard and the registry show it.
DEMO_NODE_ID = "demo-host"


def warm(ollama_url: str, model: str) -> float:
    """Load `model` into memory and keep it there; the seconds that took."""
    started = time.monotonic()
    body = json.dumps(
        {
            "model": model,
            "prompt": "hi",
            "stream": False,
            "keep_alive": "4h",
            "options": {"num_predict": 1},
        }
    ).encode()
    request = urllib.request.Request(
        f"{ollama_url}/api/generate", data=body, headers={"Content-Type": "application/json"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=300) as response:
        response.read()
    return time.monotonic() - started


class DemoStack(BrowserWalkthrough):
    """The browser check's processes, pointed at a real Ollama."""

    def __init__(self, workdir: Path, ollama_url: str, model: str) -> None:
        super().__init__(workdir)
        self.ollama_url = ollama_url
        self.model = model

    def mint_credential(self, tenant: str, hours: int = 4) -> str:
        status, text = http(
            "POST",
            f"{self.scheduler_url}/v1/credentials",
            headers=self.operator_headers(),
            body={"tenant_id": tenant, "ttl_hours": hours},
        )
        if status != 201:
            raise StepFailedError(f"POST /v1/credentials answered {status}: {text[:300]}")
        token: str = json.loads(text)["token"]
        return token

    def restart_scheduler(self) -> None:
        self._stop("scheduler")
        self.start_scheduler()

    def state(self, dashboard_url: str, requester_token: str) -> dict[str, Any]:
        return {
            "workdir": str(self.workdir),
            "scheduler_url": self.scheduler_url,
            "node_url": self.node_url,
            "dashboard_url": dashboard_url,
            "node_id": DEMO_NODE_ID,
            "model": self.model,
            "requester_token": requester_token,
            "fleet_token": self.fleet_token,
            "operator_token": self.operator_token,
            "node_token": self.node_credential,
            "stack_pid": os.getpid(),
            "pids": {name: process.pid for name, process in self.processes.items()},
        }


def start(ollama_url: str, model: str, *, website: bool = True) -> tuple[DemoStack, str]:
    """Start every process; the stack and the dashboard's URL ('' without one)."""
    verify_walkthrough.NODE_ID = DEMO_NODE_ID
    workdir = Path(tempfile.mkdtemp(prefix="pi-demo-"))
    stack = DemoStack(workdir, ollama_url, model)
    stack.make_signing_key()
    stack.start_scheduler()
    stack.start_node()
    wait_for(
        "the node to register on the mesh",
        lambda: (stack.registered_node() or {}).get("reachability") == "mesh",
        timeout=90,
    )
    dashboard = ""
    if website:
        stack.build_website()
        dashboard = stack.start_dashboard("dashboard", "127.0.0.1", stack.local_port)
    return stack, dashboard


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="llama3.2:1b")
    parser.add_argument("--state", type=Path, required=True, help="where to write the run's state")
    parser.add_argument("--no-website", action="store_true", help="skip building the dashboard")
    args = parser.parse_args(argv)

    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        os.environ.pop(name, None)
        os.environ.pop(name.lower(), None)

    print(f"warming {args.model}: {warm(args.ollama_url, args.model):.1f}s", flush=True)
    stack, dashboard = start(args.ollama_url, args.model, website=not args.no_website)
    token = stack.mint_credential("demo-developer")
    descriptor = os.open(args.state, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(stack.state(dashboard, token), handle, indent=2)
    print(f"ready: dashboard {dashboard or '(none)'}, scheduler {stack.scheduler_url}", flush=True)

    stopping = False
    restart_wanted = False

    def stop(_signum: int, _frame: Any) -> None:
        nonlocal stopping
        stopping = True

    def restart(_signum: int, _frame: Any) -> None:
        nonlocal restart_wanted
        restart_wanted = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGUSR1, restart)
    try:
        while not stopping:
            if restart_wanted:
                restart_wanted = False
                stack.restart_scheduler()
                print("scheduler restarted", flush=True)
            time.sleep(0.2)
    finally:
        stack.stop_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
