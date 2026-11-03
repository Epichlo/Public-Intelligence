"""A node's ip_address must be an address, never a URL the Scheduler will request.

node_infer_url used ip_address verbatim whenever it began with http(s)://, so a
registering node could make the Scheduler POST -- carrying a credential header -- to
any scheme, host, port and path it chose: a server-side request forgery into
whatever the Scheduler can reach. The real node always reports a resolved IP.
Audit findings M-c44962ddfb, M-03d20b873d.
"""

import pytest
from pydantic import ValidationError

from scheduler.core.node_dispatch import node_infer_url
from scheduler.models.node import GPUInfo, Node


def _node(ip: str) -> Node:
    return Node(
        node_id="n1",
        hostname="h",
        ip_address=ip,
        region="r",
        gpu=GPUInfo(name="A", vram_total_gb=8.0, vram_available_gb=8.0),
        cpu_cores=4,
        ram_total_gb=8.0,
        available_models=["m"],
    )


@pytest.mark.parametrize(
    "bad",
    [
        "http://169.254.169.254/latest/meta-data#",
        "https://internal.example/admin?",
        "10.0.0.1:9999",
        "10.0.0.1/infer",
        "user@10.0.0.1",
        "",
        "a b",
    ],
)
def test_a_url_or_garbage_is_not_an_address(bad: str) -> None:
    with pytest.raises(ValidationError):
        _node(bad)


@pytest.mark.parametrize("good", ["10.0.0.1", "127.0.0.1", "::1", "node-worker-1", "gpu.lan"])
def test_ips_and_hostnames_are_accepted(good: str) -> None:
    assert _node(good).ip_address == good


def test_the_dispatch_url_is_built_from_the_address_only() -> None:
    assert node_infer_url("10.0.0.1", 8080) == "http://10.0.0.1:8080/infer"
    assert node_infer_url("::1", 8080) == "http://[::1]:8080/infer"
    assert node_infer_url("http://evil/x#", 8080) != "http://evil/x#/infer"
