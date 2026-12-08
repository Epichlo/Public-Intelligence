"""The node's own models refuse non-finite and impossible figures.

`v < 0.0` is False for NaN, so NaN (and +inf) passed the non-negative checks on
Heartbeat and ModelInfo (M-e83ebcbb07, M-0e7d13bb3d). The node's GPUInfo mirrors
the Scheduler's, which now refuses more free VRAM than total (M-703924d82b).
"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from node.models.gpu_info import GPUInfo
from node.models.heartbeat import Heartbeat
from node.models.model_info import ModelInfo

ABSURD = [float("nan"), float("inf"), float("-inf")]


@pytest.mark.parametrize("field", ["ram_available_gb", "vram_available_gb"])
@pytest.mark.parametrize("value", ABSURD)
def test_heartbeat_free_memory_must_be_finite(field: str, value: float) -> None:
    body = {
        "node_id": "n",
        "timestamp": datetime.now(UTC),
        "queue_length": 0,
        "cpu_utilization": 1.0,
        "ram_available_gb": 8.0,
        "gpu_utilization": 1.0,
        "vram_available_gb": 8.0,
    }
    body[field] = value
    with pytest.raises(ValidationError):
        Heartbeat.model_validate(body)


@pytest.mark.parametrize("value", ABSURD)
def test_model_size_must_be_finite(value: float) -> None:
    with pytest.raises(ValidationError):
        ModelInfo(name="m", size_gb=value, family="llama", context_length=4096)


@pytest.mark.parametrize("value", ABSURD)
def test_gpu_figures_must_be_finite(value: float) -> None:
    with pytest.raises(ValidationError):
        GPUInfo(name="g", vram_total_gb=value, vram_available_gb=0.0)


def test_gpu_cannot_have_more_free_than_total() -> None:
    with pytest.raises(ValidationError):
        GPUInfo(name="g", vram_total_gb=8.0, vram_available_gb=16.0)


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_total_ram_must_be_finite(value: float) -> None:
    """M-a7ee55d322: `v <= 0.0` is False for NaN, and inf is > 0, so both registered."""
    from node.models.node_info import NodeInfo

    with pytest.raises(ValidationError):
        NodeInfo(
            node_id="n",
            hostname="h",
            region="r",
            ip_address="127.0.0.1",
            cpu_cores=4,
            ram_total_gb=value,
        )
