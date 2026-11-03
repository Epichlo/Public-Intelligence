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
        "gpu.lan\n",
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


@pytest.mark.parametrize("bad", ["::1%x@evil.example", "fe80::1%eth0", "::1%a b", "fe80::1%25"])
def test_an_ipv6_scope_id_is_not_an_address(bad: str) -> None:
    """A scope id is a name for one of the *Scheduler's* interfaces, so it is never
    meaningful in an address a remote node reports -- and Python accepts almost any
    text after the `%`. `::1%x@evil.example` passed as an IP and turned the dial URL
    into userinfo `[::1%x` plus host `evil.example]` (audit findings M-48d5958547,
    M-5157b94003)."""
    with pytest.raises(ValidationError):
        _node(bad)


@pytest.mark.parametrize(
    "bad",
    ["http://evil/", "user@host", "a b", "host\r\nX-Injected: 1", "x" * 300, "", "localhost\n"],
)
def test_a_hostname_must_be_a_hostname(bad: str) -> None:
    """`hostname` went back out in /schedule and /status unchecked: any string a node
    chose, control characters included (audit finding M-05a7f138c8)."""
    with pytest.raises(ValidationError):
        Node(**{**_node("10.0.0.1").model_dump(), "hostname": bad})


@pytest.mark.parametrize("good", ["localhost", "gpu-box.lan", "10.0.0.1", "::1"])
def test_real_hostnames_are_accepted(good: str) -> None:
    assert Node(**{**_node("10.0.0.1").model_dump(), "hostname": good}).hostname == good
