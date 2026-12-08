"""A node's ip_address must be an address, never a URL the Scheduler will request.

node_infer_url used ip_address verbatim whenever it began with http(s)://, so a
registering node could make the Scheduler POST -- carrying a credential header -- to
any scheme, host, port and path it chose: a server-side request forgery into
whatever the Scheduler can reach. The real node always reports a resolved IP.
Audit findings M-c44962ddfb, M-03d20b873d.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from scheduler.core import node_dispatch
from scheduler.core.node_dispatch import NodeDispatchError, node_infer_url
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


# --- the Scheduler side of D12: no plaintext dial off the local network --------


@pytest.mark.parametrize(
    "public",
    # 100.64.0.0/10 is CGNAT, which Tailscale uses: D19 names it as refused.
    [
        "8.8.8.8",
        "203.0.113.7",
        "node.example.com",
        "2001:db8::1",
        "134744072",
        "100.64.0.1",
        "100.101.102.103",
    ],
)
def test_a_plaintext_dial_off_the_local_network_is_refused(public: str) -> None:
    """The HTTP dial carries the node's credential and the prompt in plaintext, so an
    address off the LAN must not be dialled at all (D19, M-f55f76a706)."""
    with pytest.raises(NodeDispatchError) as refused:
        node_infer_url(public, 8080)
    assert refused.value.status == 502
    assert "mesh" in refused.value.detail


@pytest.mark.parametrize(
    "local",
    ["10.0.0.1", "192.168.1.50", "127.0.0.1", "::1", "fe80::1", "node-worker-1", "box.local"],
)
def test_a_local_address_is_still_dialled(local: str) -> None:
    """Same-host, docker-compose and LAN deployments keep the HTTP path."""
    assert node_infer_url(local, 8080).startswith("http://")


@pytest.mark.anyio
async def test_no_request_leaves_for_a_public_address() -> None:
    """Refused before the client is built: no header, no prompt, nothing on the wire."""
    post = AsyncMock()
    with patch("httpx.AsyncClient.post", new=post), pytest.raises(NodeDispatchError):
        await node_dispatch._http_infer_once(
            settings=SimpleNamespace(node_api_port=8080),
            node_id="n1",
            ip_address="203.0.113.7",
            model="m",
            prompt="secret prompt",
            token="node-credential",
        )
    post.assert_not_awaited()
