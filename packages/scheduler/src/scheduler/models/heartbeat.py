"""Heartbeat model for compute nodes in the scheduler."""

from datetime import datetime

from pi_shared.mesh_protocol import NODE_ID_PATTERN
from pydantic import BaseModel, Field

from scheduler.models.node import MAX_RAM_GB, MAX_VRAM_GB, NodeStatus


class Heartbeat(BaseModel):
    """Representation of a compute node heartbeat message.

    Contains dynamic runtime status, load information, and
    resource utilization metrics.
    """

    node_id: str = Field(
        pattern=NODE_ID_PATTERN, description="Unique identifier of the sending node"
    )
    timestamp: datetime = Field(description="Timestamp of the heartbeat")
    status: NodeStatus = Field(description="Current status of the node")
    queue_length: int = Field(ge=0, description="Current length of the request queue")
    cpu_utilization: float = Field(
        ge=0.0, le=100.0, description="Current CPU utilization percentage (0.0 - 100.0)"
    )
    ram_available_gb: float = Field(
        ge=0.0, le=MAX_RAM_GB, allow_inf_nan=False, description="Available RAM in gigabytes"
    )
    gpu_utilization: float = Field(
        ge=0.0, le=100.0, description="Current GPU utilization percentage (0.0 - 100.0)"
    )
    vram_available_gb: float = Field(
        ge=0.0, le=MAX_VRAM_GB, allow_inf_nan=False, description="Available VRAM in gigabytes"
    )
