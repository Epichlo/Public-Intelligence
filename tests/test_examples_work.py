"""The shipped demos must do what they say.

- packages/scheduler/examples/demo.py called the async registry and scheduler
  synchronously, so it crashed on its first registry call, and it printed a scoring
  formula the scheduler does not use. Audit finding M-e97c401a33.
- packages/node/examples/demo.py "verified" heartbeats by sleeping, and sent no
  credentials, so its Scheduler /nodes checks and the node's /infer could only 401.
  Audit finding M-e310ab2347.
"""

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_the_scheduler_demo_runs_to_completion() -> None:
    # cp1252 is a Windows console's encoding. The demo printed check marks it
    # cannot encode and crashed on its first line of output there (D23).
    proc = subprocess.run(
        [sys.executable, str(REPO / "packages" / "scheduler" / "examples" / "demo.py")],
        capture_output=True,
        text=True,
        encoding="cp1252",
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "Winner:" in proc.stdout
    assert "RuntimeWarning" not in proc.stderr, "a coroutine was never awaited"


def test_the_scheduler_demo_prints_the_formula_the_scheduler_uses() -> None:
    demo = (REPO / "packages" / "scheduler" / "examples" / "demo.py").read_text(encoding="utf-8")
    algorithm = (
        REPO / "packages" / "scheduler" / "src" / "scheduler" / "scheduler" / "algorithm.py"
    ).read_text(encoding="utf-8")
    for weight in ("queue_length * 0.4", "gpu_util * 0.3", "cpu_util * 0.1"):
        assert weight in algorithm and weight in demo, weight


def test_the_node_demo_authenticates_and_observes_a_heartbeat() -> None:
    demo = (REPO / "packages" / "node" / "examples" / "demo.py").read_text(encoding="utf-8")
    assert 'get(f"{scheduler_url}/nodes", headers=scheduler_headers)' in demo
    assert '"X-Network-Auth-Token": settings.network_auth_token' in demo
    assert "last_heartbeat_at" in demo
    assert "Heartbeat loop verified" not in demo


def test_the_node_demo_reads_the_inventory_as_the_operator() -> None:
    """`GET /nodes` is an operator read (decision D11), so the fleet token alone is 403.

    The demo reads the operator's token from the environment -- the node's own
    settings must never hold it -- and says so on a 403 instead of reporting that
    registration failed.
    """
    demo = (REPO / "packages" / "node" / "examples" / "demo.py").read_text(encoding="utf-8")
    assert 'os.environ.get("SCHEDULER_OPERATOR_TOKEN"' in demo
    assert 'scheduler_headers["X-Operator-Token"]' in demo
    assert "resp.status_code == 403" in demo
