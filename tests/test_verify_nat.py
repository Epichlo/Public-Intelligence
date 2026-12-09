"""The pure parts of scripts/verify_nat.py and the gate's decision about running it.

The run itself needs root and network namespaces, so the gate runs it as its own
step (D24). These tests hold what can be held without root: the command plan builds
the NAT the spec describes, teardown removes everything setup made, the capability
check refuses what cannot run, and the control is judged the way D24 says. A
negative control that "passes" on a served answer would turn a fake NAT into a
green check.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "verify_nat.py"
VERIFY = REPO_ROOT / "scripts" / "verify.sh"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_nat", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["verify_nat"] = module
    spec.loader.exec_module(module)
    return module


nat = _load()


def _flat(commands: list[list[str]]) -> list[str]:
    return [" ".join(c) for c in commands]


# -- the plan ------------------------------------------------------------------


def test_names_are_unique_per_run_and_fit_the_kernel_limit() -> None:
    a, b = nat.Topology.for_run("a1b2"), nat.Topology.for_run("c3d4")
    assert set(a.namespaces()).isdisjoint(b.namespaces())
    assert set(a.root_links()).isdisjoint(b.root_links())
    for name in [*a.veth_names(), *a.root_links()]:
        assert len(name) <= 15, name  # IFNAMSIZ - 1


def test_the_nat_masquerades_and_admits_only_replies() -> None:
    topo = nat.Topology.for_run("a1b2")
    plan = _flat(topo.setup_commands())
    in_nat = [c for c in plan if f"netns exec {topo.ns_nat} " in c]
    assert any("-t nat -A POSTROUTING" in c and "-j MASQUERADE" in c for c in in_nat)
    accept = [c for c in in_nat if "ESTABLISHED,RELATED" in c and c.endswith("-j ACCEPT")]
    drop = [c for c in in_nat if "FORWARD" in c and c.endswith("-j DROP")]
    assert accept and drop
    # Replies are admitted BEFORE new inbound is dropped; iptables is first-match.
    assert plan.index(accept[0]) < plan.index(drop[0])
    assert any("net.ipv4.ip_forward=1" in c for c in in_nat)


def test_public_has_a_route_to_home_so_a_failed_dial_is_the_nat() -> None:
    """Without the route, public -> home fails for lack of a route and proves nothing."""
    topo = nat.Topology.for_run("a1b2")
    plan = _flat(topo.setup_commands())
    assert any(
        f"-n {topo.ns_public} route add {nat.HOME_SUBNET} via {nat.NAT_OUTSIDE}" in c for c in plan
    )
    assert any(f"-n {topo.ns_home} route add default via {nat.NAT_INSIDE}" in c for c in plan)


def test_the_developer_link_reaches_public_and_not_home() -> None:
    topo = nat.Topology.for_run("a1b2")
    plan = _flat(topo.setup_commands())
    root_routes = [c for c in plan if c.startswith("ip route add") or c.startswith("ip -4 route")]
    assert not any(nat.HOME_SUBNET in c for c in root_routes)
    assert nat.SCHEDULER_ADDRESS in nat.Topology.for_run("a1b2").scheduler_url()
    # Forwarding is on only inside the NAT namespace; the root namespace is never a router.
    assert not any("ip_forward" in c and "netns exec" not in c for c in plan)


def test_the_upstream_is_private_because_d12_refuses_plain_http_off_the_lan() -> None:
    from pi_shared.locality import host_is_local

    assert host_is_local(nat.SCHEDULER_ADDRESS)
    assert host_is_local(nat.NODE_ADDRESS)


def test_teardown_removes_every_namespace_and_root_link_setup_made() -> None:
    topo = nat.Topology.for_run("a1b2")
    plan = _flat(topo.setup_commands())
    teardown = _flat(topo.teardown_commands())
    made_ns = set(re.findall(r"ip netns add (\S+)", "\n".join(plan)))
    assert made_ns == set(topo.namespaces())
    for ns in made_ns:
        assert f"ip netns del {ns}" in teardown
    # A veth in the root namespace survives its peer's namespace only if nothing
    # deletes it; delete it by name.
    for link in topo.root_links():
        assert f"ip link del {link}" in teardown


# -- what it refuses to run on ---------------------------------------------------


@pytest.mark.parametrize(
    ("platform", "euid", "found", "expected"),
    [
        ("linux", 0, {"ip", "iptables"}, None),
        ("darwin", 0, {"ip", "iptables"}, "network namespaces are Linux-only"),
        ("win32", 0, {"ip", "iptables"}, "network namespaces are Linux-only"),
        ("linux", 1000, {"ip", "iptables"}, "needs root"),
        ("linux", 0, {"iptables"}, "no `ip`"),
        ("linux", 0, {"ip"}, "no `iptables`"),
    ],
)
def test_capability_problem(
    platform: str, euid: int, found: set[str], expected: str | None
) -> None:
    problem = nat.capability_problem(platform, euid, lambda tool: tool in found)
    if expected is None:
        assert problem is None
    else:
        assert problem is not None and expected in problem


def test_cannot_run_is_exit_3_never_0(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nat, "capability_problem", lambda *_: "needs root")
    assert nat.main([]) == nat.EXIT_CANNOT_RUN == 3


# -- how the evidence is judged ----------------------------------------------------


def test_the_boundary_needs_the_nat_address_as_the_peer() -> None:
    nat.check_boundary(outbound_peer=nat.NAT_OUTSIDE, inbound_connected=False)
    with pytest.raises(nat.StepFailedError, match="not translated"):
        nat.check_boundary(outbound_peer=nat.NODE_ADDRESS, inbound_connected=False)
    with pytest.raises(nat.StepFailedError, match="reached home"):
        nat.check_boundary(outbound_peer=nat.NAT_OUTSIDE, inbound_connected=True)
    with pytest.raises(nat.StepFailedError, match="no outbound"):
        nat.check_boundary(outbound_peer=None, inbound_connected=False)


@pytest.mark.parametrize("status", [502, 503, 504])
def test_the_control_passes_when_the_dial_fails(status: int) -> None:
    nat.check_control(status, '{"error": {"message": "unreachable"}}')


def test_the_control_fails_the_run_when_a_request_is_served() -> None:
    served = '{"choices": [{"message": {"content": "[spoof-ollama:ci-test-model: hi]"}}]}'
    with pytest.raises(nat.StepFailedError, match="NAT was not real"):
        nat.check_control(200, served)
    # Spoof text in a non-200 body still means the node answered.
    with pytest.raises(nat.StepFailedError, match="NAT was not real"):
        nat.check_control(502, served)


def test_the_served_run_must_not_have_dialled_http() -> None:
    nat.check_dispatch_log(
        '{"event": "node_dispatch_mesh"}\n{"event": "node_dispatch_mesh_stream"}'
    )
    with pytest.raises(nat.StepFailedError, match="HTTP"):
        nat.check_dispatch_log('{"event": "node_dispatch_mesh"}\n{"event": "node_dispatch_http"}')
    with pytest.raises(nat.StepFailedError, match="mesh"):
        nat.check_dispatch_log('{"event": "something_else"}')
    # A failed HTTP attempt is a fallback from the mesh too, not only a successful one.
    failed_dial = '{"url": "http://192.168.77.2:8100/infer", "event": "node_infer_request_failed"}'
    with pytest.raises(nat.StepFailedError, match="HTTP"):
        nat.check_dispatch_log('{"event": "node_dispatch_mesh"}\n' + failed_dial)


def test_the_control_must_have_dialled_the_node_over_http() -> None:
    """The Scheduler logs `node_dispatch_http` only after a dial succeeds; a failed
    dial logs `node_infer_request_failed` with the URL. Either, naming the node's
    address, shows the HTTP path was tried; a failure for any other reason says
    nothing about the NAT."""
    nat.check_control_dialled(
        '{"url": "http://192.168.77.2:8100/infer", "event": "node_infer_request_failed"}'
    )
    with pytest.raises(nat.StepFailedError, match="without an HTTP dial"):
        nat.check_control_dialled('{"event": "node_infer_no_credential"}')
    with pytest.raises(nat.StepFailedError, match="without an HTTP dial"):
        nat.check_control_dialled(
            '{"url": "http://10.0.0.9:8100/infer", "event": "node_infer_request_failed"}'
        )


# -- the gate's decision ----------------------------------------------------------


def _gate_block() -> str:
    text = VERIFY.read_text(encoding="utf-8")
    block = re.search(r"# >>> nat traversal mode\n(.*?)# <<< nat traversal mode", text, re.S)
    assert block, "verify.sh lost its nat traversal mode block"
    return block.group(1)


def _mode(tmp_path: Path, *, uid: str, sudo_ok: bool, ci: str | None, uname: str) -> str:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in {
        "id": f'echo "{uid}"',
        "uname": f'echo "{uname}"',
        "sudo": "exit 0" if sudo_ok else "exit 1",
        "ip": "exit 0",
        "iptables": "exit 0",
    }.items():
        tool = bindir / name
        tool.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        tool.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "CI"}
    env["PATH"] = f"{bindir}{os.pathsep}{env['PATH']}"
    if ci is not None:
        env["CI"] = ci
    result = subprocess.run(
        [bash(), "-c", _gate_block() + "nat_mode\n"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return result.stdout.strip()


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="fake tools are sh scripts")


@posix_only
def test_the_gate_runs_it_directly_as_root(tmp_path: Path) -> None:
    assert _mode(tmp_path, uid="0", sudo_ok=False, ci=None, uname="Linux") == "root"


@posix_only
def test_the_gate_uses_sudo_only_in_ci(tmp_path: Path) -> None:
    assert _mode(tmp_path, uid="1001", sudo_ok=True, ci="true", uname="Linux") == "sudo"


@posix_only
def test_the_gate_never_escalates_outside_ci(tmp_path: Path) -> None:
    """A developer's cached sudo must not turn into a root run they did not ask for."""
    mode = _mode(tmp_path, uid="1000", sudo_ok=True, ci=None, uname="Linux")
    assert mode.startswith("skip:"), mode
    assert "root" in mode


@posix_only
def test_the_gate_skips_off_linux(tmp_path: Path) -> None:
    mode = _mode(tmp_path, uid="0", sudo_ok=True, ci="true", uname="Darwin")
    assert mode.startswith("skip:") and "Linux" in mode


def test_the_gate_records_exit_3_as_unverified() -> None:
    text = VERIFY.read_text(encoding="utf-8")
    step = text[text.index("# >>> nat traversal mode") :]
    assert "verify_nat.py" in step
    assert re.search(r"-eq 3\b.*SKIPPED\+=", step, re.S), "exit 3 must land in SKIPPED"


def test_a_topology_that_cannot_be_built_is_a_fail_with_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """e.g. a kernel without the iptables nat table: FAIL, said plainly, and torn down."""
    ran: list[list[str]] = []

    def fake_run(argv: list[str]) -> None:
        if "MASQUERADE" in argv:
            raise nat.StepFailedError("iptables: table `nat' does not exist")
        ran.append(argv)

    torn: list[list[str]] = []
    monkeypatch.setattr(nat, "capability_problem", lambda *_: None)
    monkeypatch.setattr(nat, "_run", fake_run)
    monkeypatch.setattr(nat, "_strip_proxies", lambda: None)
    monkeypatch.setattr(nat.signal, "signal", lambda *_: None)
    monkeypatch.setattr(nat.subprocess, "run", lambda argv, **_: torn.append(argv))
    assert nat.main([]) == 1
    assert any(argv[:3] == ["ip", "netns", "del"] for argv in torn)
