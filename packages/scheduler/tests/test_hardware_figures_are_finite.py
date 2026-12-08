"""Hardware figures a node reports must be finite and physically plausible.

Pydantic accepts float('inf') for a plain float field. A node reporting infinite
VRAM passed every capacity check in matchmaking and accrued infinite credit, since
credit scales with VRAM (audit findings M-4b84f20a9d, M-ccfac853aa). The Scheduler is
the trust boundary, so the bound lives in its schema.
"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from scheduler.models.heartbeat import Heartbeat
from scheduler.models.node import GPUInfo, Node

ABSURD = [float("inf"), float("-inf"), float("nan"), 1e30]


@pytest.mark.parametrize("value", ABSURD)
def test_gpu_vram_must_be_finite_and_plausible(value: float) -> None:
    with pytest.raises(ValidationError):
        GPUInfo(name="A", vram_total_gb=value, vram_available_gb=1.0)
    with pytest.raises(ValidationError):
        GPUInfo(name="A", vram_total_gb=80.0, vram_available_gb=value)


@pytest.mark.parametrize("value", ABSURD)
def test_node_ram_must_be_finite_and_plausible(value: float) -> None:
    with pytest.raises(ValidationError):
        Node(
            node_id="n",
            hostname="h",
            ip_address="10.0.0.1",
            region="r",
            gpu=GPUInfo(name="A", vram_total_gb=8.0, vram_available_gb=8.0),
            cpu_cores=4,
            ram_total_gb=value,
        )


@pytest.mark.parametrize("field", ["vram_available_gb", "ram_available_gb"])
@pytest.mark.parametrize("value", ABSURD)
def test_heartbeat_free_memory_must_be_finite_and_plausible(field: str, value: float) -> None:
    body = {
        "node_id": "n",
        "timestamp": datetime.now(UTC),
        "status": "online",
        "queue_length": 0,
        "cpu_utilization": 1.0,
        "ram_available_gb": 8.0,
        "gpu_utilization": 1.0,
        "vram_available_gb": 8.0,
    }
    body[field] = value
    with pytest.raises(ValidationError):
        Heartbeat(**body)


def test_real_hardware_still_validates() -> None:
    GPUInfo(name="H100", vram_total_gb=80.0, vram_available_gb=79.5)
    GPUInfo(name="cpu-only", vram_total_gb=0.0, vram_available_gb=0.0)
