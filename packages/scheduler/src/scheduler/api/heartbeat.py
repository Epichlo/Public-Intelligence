"""Heartbeat receiver endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status

from scheduler.api.auth import verify_auth_token
from scheduler.api.nodes import _matches, get_registry
from scheduler.models.heartbeat import Heartbeat
from scheduler.registry.node_registry import NodeRegistry

router = APIRouter(tags=["heartbeat"])

RegistryDep = Annotated[NodeRegistry, Depends(get_registry)]


@router.post(
    "/heartbeat",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(verify_auth_token)],
)
async def receive_heartbeat(
    heartbeat: Heartbeat,
    registry: RegistryDep,
    x_network_auth_token: Annotated[str | None, Header(alias="X-Network-Auth-Token")] = None,
    x_node_credential: Annotated[str | None, Header(alias="X-Node-Credential")] = None,
) -> dict[str, str]:
    """Receive a heartbeat update from a compute node -- that node, and only it.

    The body names the node, and the fleet token every admitted node holds was the only
    check, so any node could forge another's free VRAM or status and steer dispatch
    (audit finding M-c7914160fe). An unknown node still gets 404, which is what tells a
    node to re-register after a Scheduler restart (ROADMAP 1.6).
    """
    if await registry.exists(heartbeat.node_id) and not _matches(
        x_node_credential or x_network_auth_token, registry.get_node_token(heartbeat.node_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A heartbeat must carry the reporting node's own X-Node-Credential.",
        )
    try:
        await registry.update_heartbeat(heartbeat)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Node not found: {heartbeat.node_id}",
        ) from None
    return {"status": "ok"}
