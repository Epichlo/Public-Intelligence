"""A node that cannot register says why, where the host can read it.

A wrong fleet token was logged as "Scheduler unreachable" and `/health/ready`
reported `scheduler_registered: false` with no reason at all, so a host saw a
running daemon that never served. See specs/host-is-told-whether-it-registered.md.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from node.api.inference import registration_problem
from node.main import app


@pytest.mark.parametrize(
    ("error", "kind", "hint_contains"),
    [
        (
            "Scheduler request POST /nodes/register failed with status 401: secret body",
            "Scheduler HTTP 401",
            "NODE_FLEET_TOKEN",
        ),
        (
            "Scheduler request POST /nodes/register failed with status 403: secret body",
            "Scheduler HTTP 403",
            "invite",
        ),
        (
            "Scheduler request POST /nodes/register failed with status 422: secret body",
            "Scheduler HTTP 422",
            "NODE_ID",
        ),
        (
            "Scheduler request POST /nodes/register failed with status 500: secret body",
            "Scheduler HTTP 500",
            "Scheduler's log",
        ),
        (
            "Scheduler request POST /nodes/register failed: connect to http://10.0.0.9:8000",
            "Scheduler unreachable",
            "NODE_SCHEDULER_URL",
        ),
    ],
)
def test_each_failure_has_a_kind_and_a_next_step(error: str, kind: str, hint_contains: str) -> None:
    problem = registration_problem(error)

    assert problem is not None
    assert problem["kind"] == kind
    assert hint_contains in problem["hint"]
    # /health/ready is unauthenticated: never the Scheduler's reply or its address.
    assert "secret body" not in str(problem)
    assert "10.0.0.9" not in str(problem)


def test_no_error_is_no_problem() -> None:
    assert registration_problem(None) is None


class _Runtime:
    is_running = True
    registration_status = "pending"
    last_registration_error = "Scheduler request POST /nodes/register failed with status 401: x"
    last_heartbeat_at = None
    last_heartbeat_ok = False
    last_heartbeat_error = None
    zenoh_client = None


class _Ollama:
    async def health(self) -> bool:
        return True


def _ready(runtime: Any) -> dict[str, Any]:
    saved = {k: getattr(app.state, k, None) for k in ("runtime", "ollama_client")}
    app.state.runtime = runtime
    app.state.ollama_client = _Ollama()
    try:
        body: dict[str, Any] = TestClient(app).get("/health/ready").json()
        return body
    finally:
        for key, value in saved.items():
            setattr(app.state, key, value)


def test_readiness_reports_why_registration_is_outstanding() -> None:
    body = _ready(_Runtime())

    assert body["scheduler_registered"] is False
    assert body["registration_error"] == "Scheduler HTTP 401"
    assert "NODE_FLEET_TOKEN" in body["registration_hint"]


def test_readiness_reports_nothing_once_registered() -> None:
    runtime = _Runtime()
    runtime.registration_status = "registered"
    runtime.last_registration_error = None  # type: ignore[assignment]

    body = _ready(runtime)

    assert body["scheduler_registered"] is True
    assert body["registration_error"] is None
    assert body["registration_hint"] is None


async def test_the_runtime_remembers_the_failure_and_forgets_it_on_success() -> None:
    from unittest.mock import AsyncMock, MagicMock

    from node.clients import SchedulerError
    from node.core.configuration import Settings
    from node.models import NodeInfo
    from node.models.gpu_info import cpu_only_gpu
    from node.runtime import Runtime

    scheduler = AsyncMock()
    runtime = Runtime(
        settings=Settings(node_id="test-node", hostname="localhost", region="local"),
        scheduler_client=scheduler,
        ollama_client=AsyncMock(),
        zenoh_client=MagicMock(),
    )
    info = NodeInfo(
        node_id="test-node",
        hostname="localhost",
        region="local",
        ip_address="127.0.0.1",
        cpu_cores=4,
        ram_total_gb=8.0,
        gpu=cpu_only_gpu(),
        available_models=[],
    )
    assert runtime.last_registration_error is None

    scheduler.register.side_effect = SchedulerError("failed with status 401: no", status_code=401)
    with pytest.raises(SchedulerError):
        await runtime._attempt_registration(info)
    assert runtime.last_registration_error == "failed with status 401: no"

    scheduler.register.side_effect = None
    scheduler.register.return_value = True
    await runtime._attempt_registration(info)
    assert runtime.last_registration_error is None
