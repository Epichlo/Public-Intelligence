"""Host node control, telemetry, and sandbox log monitoring endpoints."""

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from node.api.auth import verify_node_auth
from node.clients.scheduler import SchedulerClient, SchedulerError
from node.core.configuration import Settings, get_settings
from node.core.runtime import sandbox_log_buffer
from node.telemetry.collector import TelemetryCollector

# Applied at router level, not per route: every endpoint here controls or
# discloses host state, so a route added later is protected by default rather
# than by remembering to decorate it.
router = APIRouter(dependencies=[Depends(verify_node_auth)])


class NodeControlRequest(BaseModel):
    """Request payload for node control endpoint."""

    action: str = Field(..., description="Action to perform: 'start' or 'stop'")


class NodeControlResponse(BaseModel):
    """Response payload for node control endpoint."""

    status: str
    action: str
    runtime_running: bool


class NodeTelemetryResponse(BaseModel):
    """Response payload for local node telemetry endpoint."""

    node_id: str
    cpu_utilization: float
    ram_used_bytes: int
    ram_total_bytes: int
    gpu_utilization: float
    vram_used_bytes: int
    vram_total_bytes: int
    wan_connected: bool
    status: str


@router.get(
    "/api/v1/node/telemetry",
    response_model=NodeTelemetryResponse,
    summary="Get real-time local node hardware telemetry and P2P state",
)
async def get_node_telemetry(
    fastapi_request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> NodeTelemetryResponse:
    """Retrieve real-time host hardware metrics and P2P connection status.

    With no runtime, the node id comes from the injected Settings, not a
    `get_settings()` call inside the route (which ignored a dependency override).
    """
    runtime = getattr(fastapi_request.app.state, "runtime", None)

    node_id = "unknown-node"
    if runtime is not None and getattr(runtime, "settings", None) is not None:
        node_id = runtime.settings.node_id
    else:
        node_id = settings.node_id

    collector = TelemetryCollector()
    metrics = await collector.collect()

    zenoh_client = getattr(runtime, "zenoh_client", None) if runtime is not None else None
    wan_connected = False
    if runtime is not None and runtime.is_running and zenoh_client is not None:
        conn = zenoh_client.is_connected()
        wan_connected = bool(await conn) if asyncio.iscoroutine(conn) else bool(conn)

    status_str = "ready" if (runtime is not None and runtime.is_running) else "stopped"

    return NodeTelemetryResponse(
        node_id=node_id,
        cpu_utilization=float(metrics.get("cpu_utilization", 0.0)),
        ram_used_bytes=int(metrics.get("ram_used_bytes", 0)),
        ram_total_bytes=int(metrics.get("ram_total_bytes", 0)),
        gpu_utilization=float(metrics.get("gpu_utilization", 0.0)),
        vram_used_bytes=int(metrics.get("vram_used_bytes", 0)),
        vram_total_bytes=int(metrics.get("vram_total_bytes", 0)),
        wan_connected=wan_connected,
        status=status_str,
    )


@router.get(
    "/api/v1/node/contribution",
    summary="What this node served and contributed, as the Scheduler recorded it",
)
async def get_node_contribution(fastapi_request: Request) -> dict[str, Any]:
    """Relay this node's own usage and credit figures from the Scheduler (D15).

    The host's dashboard reads this instead of asking the Scheduler itself, because
    the Scheduler's usage reads need the operator token and a host does not hold it.
    The node asks with its own credential and can only be told about itself.

    Every Scheduler-side failure is a 502 here, including a refusal. Relaying a 401
    or 403 would read to the dashboard as this node rejecting the dashboard's own
    token, which is a different problem with a different fix. The Scheduler's reply
    text is not relayed; its status is.
    """
    from node.core.configuration import get_settings

    runtime = getattr(fastapi_request.app.state, "runtime", None)
    settings = getattr(runtime, "settings", None) or get_settings()
    client = getattr(fastapi_request.app.state, "scheduler_client", None) or SchedulerClient(
        settings
    )
    try:
        figures: dict[str, Any] = await client.contribution(settings.node_id)
    except SchedulerError as error:
        if error.status_code is None:
            detail = "The Scheduler could not be reached, so this node's figures are unknown."
        else:
            detail = (
                f"The Scheduler refused this node's request for its own figures "
                f"(HTTP {error.status_code}). Check that the node is registered and that "
                "NODE_FLEET_TOKEN matches the Scheduler's fleet token."
            )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail) from error
    return figures


@router.post(
    "/api/v1/node/control",
    response_model=NodeControlResponse,
    summary="Control host node execution runtime status (start/stop)",
)
async def control_node(
    payload: NodeControlRequest,
    fastapi_request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> NodeControlResponse:
    """Trigger host node runtime start/stop execution sequence.

    A runtime built here is built from the injected Settings, like every other
    request-time read.
    """
    action = payload.action.strip().lower()
    if action not in ("start", "stop"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid action. Must be 'start' or 'stop'.",
        )

    runtime = getattr(fastapi_request.app.state, "runtime", None)
    if runtime is None:
        from node.runtime import Runtime

        runtime = Runtime(settings)
        fastapi_request.app.state.runtime = runtime

    if action == "start" and not runtime.is_running:
        await runtime.start()
    elif action == "stop" and runtime.is_running:
        await runtime.stop()

    return NodeControlResponse(
        status="ok",
        action=action,
        runtime_running=runtime.is_running,
    )


@router.get(
    "/api/v1/sandbox/logs",
    summary="Get recent Docker sandbox execution logs",
)
async def get_sandbox_logs(limit: int = 100) -> dict[str, Any]:
    """Retrieve recent Docker sandbox container execution log entries."""
    entries = sandbox_log_buffer.get_logs(limit=limit)
    formatted_logs = [f"[{e['timestamp']}] [{e['stream']}] {e['message']}" for e in entries]
    return {
        "logs": formatted_logs,
        "entries": entries,
    }


@router.get(
    "/api/v1/sandbox/logs/stream",
    summary="Stream real-time Docker sandbox execution logs as SSE",
)
async def stream_sandbox_logs(
    fastapi_request: Request,
    max_events: int | None = None,
) -> StreamingResponse:
    """Stream real-time Docker sandbox execution logs as SSE events."""

    async def log_generator() -> AsyncGenerator[str, None]:
        queue = sandbox_log_buffer.subscribe()
        count = 0
        try:
            for entry in sandbox_log_buffer.get_logs(limit=50):
                formatted = f"[{entry['timestamp']}] [{entry['stream']}] {entry['message']}"
                payload = json.dumps({"entry": entry, "log": formatted})
                yield f"data: {payload}\n\n"
                count += 1
                if max_events is not None and count >= max_events:
                    return

            while True:
                if await fastapi_request.is_disconnected():
                    break
                try:
                    entry = await asyncio.wait_for(queue.get(), timeout=0.1)
                    formatted = f"[{entry['timestamp']}] [{entry['stream']}] {entry['message']}"
                    payload = json.dumps({"entry": entry, "log": formatted})
                    yield f"data: {payload}\n\n"
                    count += 1
                    if max_events is not None and count >= max_events:
                        break
                except TimeoutError:
                    if max_events is not None:
                        break
                    yield ": keep-alive\n\n"
        finally:
            sandbox_log_buffer.unsubscribe(queue)

    return StreamingResponse(log_generator(), media_type="text/event-stream")
