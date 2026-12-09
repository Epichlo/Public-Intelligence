# Spec: a node behind a NAT serves a request (ROADMAP 1.5)

## What this does

ROADMAP 1.5 is "the top priority" and, by D8, the product: a host behind NAT, with
no port forwarding, serves an OpenAI-compatible request. On 2026-08-11 a second
machine served one over the mesh, but both machines sat on adjacent private
subnets, so no NAT was crossed. This builds the missing half as a check:
`scripts/verify_nat.py`. It builds a real kernel NAT out of Linux network
namespaces, starts a real Scheduler on the "public" side and a real Node behind
the NAT, and drives a developer's request through it. It also shows that the
same request **fails** when the Scheduler has to dial the node, so a pass shows
that the mesh crosses the NAT and the boundary is real. Decision:
[D24](../docs/decisions/D24-what-counts-as-crossing-a-nat.md).

## Done looks like

- [ ] **Topology.** `scripts/verify_nat.py` creates three namespaces:
  - `public`: the Scheduler and its Zenoh router.
  - `nat`: a router with `iptables` MASQUERADE, accepting inbound only for
    ESTABLISHED/RELATED.
  - `home`: the Node and a stand-in Ollama.

  The developer reaches `public` over a fourth veth from the script's own
  namespace. Addresses: `public` is 10.99.0.0/24 (Scheduler 10.99.0.1, the
  NAT's outside 10.99.0.2), `home` is 192.168.77.0/24, the developer link is
  10.98.0.0/30. The upstream side is private on purpose. D12 lets a node use
  plain HTTP only toward a local address, so a Scheduler on a public address
  needs HTTPS, which is N3. That reruns this harness with a public address and
  TLS. Double NAT and carrier-grade NAT look like this anyway: the NAT's
  outside address is private. Every namespace, veth and rule it made is removed on exit, also on
  failure and on Ctrl-C.
- [ ] **The boundary is shown, not assumed** (step "boundary"). Before any
  Pi process starts:
  - From `home`, a TCP connection to `public` succeeds, and the public side sees
    the **NAT's** address as the peer, not the home address.
  - From `public`, a TCP connection to the home address fails, even though
    `public` has a route to the home subnet via the NAT. So the NAT's filter
    stops it, not a missing route.
- [ ] **The node registers from behind the NAT.** It advertises its real home
  address (`192.168.77.2`), and the registry shows `reachability: mesh`.
- [ ] **A request is served across the NAT.** A credential is issued and
  `/v1/models` lists the model. A non-streamed completion and a streamed one
  both return the stand-in's text, and the stream ends with `[DONE]`. The
  Scheduler's log shows the mesh dispatch for each, and no HTTP dial to the
  node.
- [ ] **Control: the HTTP path cannot cross.** The run is repeated with
  `SCHEDULER_MESH_INFERENCE_ENABLED=false`. The same request does not succeed,
  and no stand-in text reaches the developer. If this control passes a request,
  the NAT was not real and the run fails.
- [ ] **Cannot run → exit 3, never 0.** Not Linux, not root, or no `ip` or
  `iptables`: the script prints why and exits 3.
- [ ] **The gate runs it.** It runs as root directly. In CI it runs through
  `sudo -n`. Anywhere else it is recorded as UNVERIFIED with the reason, never
  as a pass. A test checks the gate's decision on all three paths, and that
  exit 3 is reported as UNVERIFIED.
- [ ] Unit tests in `tests/test_verify_nat.py` cover the pure parts: the
  command plan, cleanup, how the control is judged, and the capability check.
  Each was seen red first.
- [ ] ROADMAP 1.5 and `docs/PREMISES.md` P2 are updated to say exactly what
  this shows and what it does not.

## Out of scope

- **A NAT run by an ISP or a home router.** This is the Linux kernel's NAT:
  conntrack plus MASQUERADE, address- and port-restricted for unsolicited
  inbound. Carrier-grade NAT, symmetric-NAT quirks, UDP, MTU and real
  latency/loss are not exercised. A host on a genuinely separate network (a
  phone hotspot) is still the definitive test, and stays UNVERIFIED.
- macOS and Windows: there are no network namespaces there. The check is
  UNVERIFIED on those CI legs.
- TLS between the two sides (N3).

## Verification

```
sudo .venv/bin/python scripts/verify_nat.py      # or as root
.venv/bin/python -m pytest tests/test_verify_nat.py -q
./scripts/verify.sh                               # step "NAT traversal (kernel namespaces)"
```

## Notes / open questions

- The Zenoh router may try to dial the node's advertised peer locators, which
  are behind the NAT. That fails, and should not matter, because the node holds
  the session it dialled. If it causes delay, the run says so; nothing is
  patched to hide it.
