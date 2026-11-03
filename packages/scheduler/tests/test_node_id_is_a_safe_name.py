"""A node id must be a plain name: it is spliced into Zenoh key expressions.

node_id was an unconstrained str. Zenoh treats '*', '**' and '/' as wildcards and
separators, so a node registering "*" or "a/b" put a wildcard into
public-intelligence/net/<id>/infer and its heartbeat topic, matching other nodes'
traffic (audit findings M-5ac473d974, M-29e1da7551, M-790b27dcaf).
"""

from datetime import UTC, datetime

import pytest
from pi_shared.mesh_protocol import infer_key_expr
from pydantic import ValidationError

from scheduler.models.heartbeat import Heartbeat
from tests.factories import make_node

BAD = ["*", "**", "a/b", "node-1/*", "$*", "a b", "", "x" * 129, "-leading", "node\n"]
GOOD = ["node-1", "Node-A", "client_local", "gpu.host.lan", "n1"]


@pytest.mark.parametrize("bad", BAD)
def test_unsafe_ids_are_rejected_everywhere(bad: str) -> None:
    with pytest.raises(ValidationError):
        make_node(bad)
    with pytest.raises(ValidationError):
        Heartbeat(
            node_id=bad,
            timestamp=datetime.now(UTC),
            status="online",
            queue_length=0,
            cpu_utilization=1.0,
            ram_available_gb=1.0,
            gpu_utilization=1.0,
            vram_available_gb=1.0,
        )
    with pytest.raises(ValueError):
        infer_key_expr(bad)


@pytest.mark.parametrize("good", GOOD)
def test_plain_names_are_accepted(good: str) -> None:
    assert make_node(good).node_id == good
    assert infer_key_expr(good) == f"public-intelligence/net/{good}/infer"
