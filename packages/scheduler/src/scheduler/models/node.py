"""Node representation models for compute nodes in the scheduler."""

import ipaddress
import re
from enum import StrEnum
from typing import Annotated

from pi_shared.mesh_protocol import NODE_ID_PATTERN
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from scheduler.models.inference import MAX_MODEL_NAME_CHARS

# Upper bounds on self-reported hardware: far above any real host, far below what
# breaks arithmetic. One GPU board tops out near 200 GB; this allows a large multi-GPU
# total. Shared by Node, GPUInfo and Heartbeat.
MAX_VRAM_GB = 4096.0
MAX_RAM_GB = 65536.0

# How many model names one node may advertise. Each goes into GET /v1/models, which
# every requester reads; real hosts hold a handful (M-8fe4c55d6c).
MAX_ADVERTISED_MODELS = 1024

# A model name as Ollama spells one: printable ASCII, no whitespace, no control
# characters, as long as the gateway lets a requester ask for (MAX_MODEL_NAME_CHARS).
ModelName = Annotated[
    str, StringConstraints(min_length=1, max_length=MAX_MODEL_NAME_CHARS, pattern=r"^[!-~]+$")
]


class NodeStatus(StrEnum):
    """Operational status of a compute node."""

    ONLINE = "online"
    OFFLINE = "offline"
    BUSY = "busy"
    UNKNOWN = "unknown"


class GPUInfo(BaseModel):
    """GPU hardware information for a compute node."""

    name: str = Field(description="GPU model name, or 'cpu-only' when there is no GPU")
    # `ge=0`, not `gt=0`: a host with no GPU must be able to say so. This was `gt=0`
    # only because every node hardcoded a 16 GB "unknown" card at registration and so
    # trivially satisfied it. A CPU-only node reporting 0.0 is filtered out of any task
    # carrying `min_vram_gb`, which is the correct outcome; `algorithm.py` already
    # guards its `vram_available / vram_total` ratio against a zero denominator.
    # Mirrored by `node.models.gpu_info.GPUInfo` -- if this changes, that must too.
    # Finite and bounded: plain float fields accept inf, and a node reporting infinite
    # VRAM passed every capacity check and accrued infinite credit (M-4b84f20a9d).
    vram_total_gb: float = Field(
        ge=0,
        le=MAX_VRAM_GB,
        allow_inf_nan=False,
        description="Total VRAM in gigabytes; 0.0 if no GPU",
    )
    vram_available_gb: float = Field(
        ge=0, le=MAX_VRAM_GB, allow_inf_nan=False, description="Available VRAM in gigabytes"
    )

    @model_validator(mode="after")
    def _free_within_total(self) -> "GPUInfo":
        # A card cannot have more free memory than it has (M-703924d82b). The
        # node's probes already clamp (node.core.hardware), so only a hand-built
        # or patched payload trips this.
        if self.vram_available_gb > self.vram_total_gb:
            msg = "vram_available_gb cannot exceed vram_total_gb"
            raise ValueError(msg)
        return self


class Node(BaseModel):
    """Representation of a compute node in the scheduler network.

    Contains identity, hardware capabilities, and loaded models.
    This is a pure data model with no business logic, storage,
    or networking.
    """

    node_id: str = Field(
        pattern=NODE_ID_PATTERN,
        description="Unique identifier for the node; a plain name, since it is spliced into Zenoh key expressions",
    )
    hostname: str = Field(description="Node hostname")
    ip_address: str = Field(description="Node IP address")
    region: str = Field(description="Geographic region of the node")
    gpu: GPUInfo = Field(description="GPU hardware information")
    cpu_cores: int = Field(gt=0, description="Number of CPU cores")
    ram_total_gb: float = Field(
        gt=0, le=MAX_RAM_GB, allow_inf_nan=False, description="Total RAM in gigabytes"
    )
    available_models: list[ModelName] = Field(
        default_factory=list,
        max_length=MAX_ADVERTISED_MODELS,
        description="Loaded model identifiers",
    )

    @field_validator("ip_address")
    @classmethod
    def _address_not_url(cls, v: str) -> str:
        return validate_node_address(v)

    # `hostname` goes back out in /schedule and /status, so it is a name, not "any
    # string a node chose" (M-05a7f138c8). Looser than the dialled address: it is
    # displayed, never dialled, and real hostnames carry underscores.
    @field_validator("hostname")
    @classmethod
    def _hostname_is_a_name(cls, v: str) -> str:
        if _DISPLAY_HOSTNAME.fullmatch(v):
            return v
        return validate_node_address(v)


class ModelCatalogueUpdate(BaseModel):
    """Body of `PUT /nodes/{node_id}/models`.

    Deliberately carries only the model list. A node refreshing its catalogue must
    not be able to restate its hardware along the way -- `gpu` and `ram_total_gb`
    are measured on the host once per process and are not runtime-variable, so a
    refresh path that accepted them would only be a way to re-introduce the
    self-asserted figures that 1.2 removed.
    """

    # Required: a default of [] let a body that omitted or misspelled the field
    # unadvertise every model the node had (M-6341178050). An empty list, sent on
    # purpose, still means "serving nothing right now".
    available_models: list[ModelName] = Field(
        ...,
        max_length=MAX_ADVERTISED_MODELS,
        description="Model identifiers the node can currently serve",
    )


class Reachability(StrEnum):
    """How the Scheduler can actually reach a node."""

    MESH = "mesh"
    HTTP = "http"


# An RFC 1123 hostname: dot-separated labels of letters, digits and inner hyphens.
_HOSTNAME = re.compile(
    r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)


_DISPLAY_HOSTNAME = re.compile(r"^[A-Za-z0-9._-]{1,253}$")


def validate_node_address(value: str) -> str:
    """An IP address or a bare hostname -- never a URL, port, path or credential.

    The Scheduler dials this address. It used to accept a full URL here and request
    it verbatim, so a registering node could aim an authenticated POST at any scheme,
    host, port and path the Scheduler can reach (audit finding M-c44962ddfb).
    """
    # No IPv6 scope id. It names one of the Scheduler's own interfaces, so a remote
    # node has no meaningful one to report, and Python accepts nearly any text after
    # the `%`: `::1%x@evil.example` parsed as an IP and made the dial URL's host
    # `evil.example]` (M-48d5958547, M-5157b94003).
    if "%" not in value:
        try:
            ipaddress.ip_address(value)
            return value
        except ValueError:
            pass
    if _HOSTNAME.fullmatch(value):
        return value
    msg = "ip_address must be an IP address or a hostname, not a URL or host:port"
    raise ValueError(msg)


class NodeView(Node):
    """A node as presented by `GET /nodes`, with how it is reachable.

    `ip_address` on its own is misleading: every installer-provisioned node
    registers `127.0.0.1`, which would be the Scheduler dialling itself. Dispatch
    actually reaches those nodes over the Zenoh mesh. This carries that distinction
    into the API so a reader is not left inferring reachability from an address
    that does not support the inference.

    `reachability` is populated from the registry's own mesh observations by
    `from_node`, never from the registration payload -- it is excluded from `Node`
    for the same reason the per-node token is: a node must not be able to assert it.
    """

    reachability: Reachability = Field(
        description="How dispatch reaches this node: observed on the mesh, or HTTP only"
    )

    @classmethod
    def from_node(cls, node: Node, *, mesh_reachable: bool) -> "NodeView":
        """Build a view of `node`, stamping reachability the registry observed."""
        return cls(
            **node.model_dump(),
            reachability=Reachability.MESH if mesh_reachable else Reachability.HTTP,
        )
