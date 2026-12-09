# D24 — What counts as crossing a NAT?

*2026-12-09. ROADMAP 1.5, the item ROADMAP calls the top priority and D8 calls the
differentiator.*

## Question

1.5 has been "half earned" since 2026-08-11. A node on a second machine served a
request over the mesh, but both machines were on adjacent private subnets of one
network, so no NAT was crossed. The cheapest real test named then was a phone
hotspot, and it was never run, because no session had a second network. What
should count as evidence that a host behind a NAT, with no port forwarding, serves
a request? And can the gate run it?

## Decision

1. **A kernel NAT built from network namespaces counts as a NAT crossing, for the
   mechanism.** `scripts/verify_nat.py` puts the Scheduler in one namespace and the
   Node behind a second one that does `iptables` MASQUERADE and drops unsolicited
   inbound. That is the same conntrack-and-masquerade a Linux-based home router
   performs. The node's process, its sockets, its Zenoh session and the Scheduler
   are all real and unmodified. Only where the packets travel is changed.
   The NAT's outside network is private (10.99.0.0/24). D12 lets a node send its
   credential over plain HTTP only to a local address, and this check is about the
   NAT, not about TLS. A public upstream with TLS is the next step (ROADMAP N3), on
   the same harness.
2. **The boundary is measured before it is relied on.** The run proves both
   directions before starting a Pi process: home → public works and arrives from
   the NAT's address, and public → home fails even with a route. A NAT that
   silently let traffic through would make the rest of the run worthless.
3. **A negative control is part of the check.** The same request is sent with mesh
   inference turned off, so the Scheduler must dial the node over HTTP. It must not
   succeed. That proves it is the node's own outbound mesh session that crosses
   the NAT, and that the topology would have caught a design that needed port
   forwarding. This is the claim D8 rests on.
4. **The gate runs it where it can, and says so where it cannot.** It needs Linux,
   root, `ip` and `iptables`:
   - Run as root: the check runs directly.
   - In CI (`CI=true`) where `sudo -n` works: the check runs as root through it.
     GitHub's Ubuntu runners allow this.
   - Anywhere else: the check is UNVERIFIED, with the reason. That covers a
     developer's machine without root, macOS and Windows.

   The gate never asks for a password, and never escalates outside CI. That
   would surprise a developer whose sudo happens to be cached.

## What it costs

- **This is not an ISP's NAT.** Carrier-grade NAT, symmetric NAT, UDP hole
  punching, MTU and real latency or loss are not exercised. The design does not
  depend on any of them: the node dials out over TCP and keeps the session. But
  "a host on a genuinely separate network served a request" is still unearned,
  and ROADMAP keeps saying so.
- **Root in CI.** The check's harness runs as root on CI runners. It creates and
  deletes only its own namespaces, veths and rules, with names unique to the run.
- **A second gate step that only some machines run.** A local PASS without root
  lists it under UNVERIFIED, so it is weaker than CI's PASS, as the gate already
  says for other steps.

## What changes in the code

`scripts/verify_nat.py` (new), `scripts/verify.sh` (one step),
`tests/test_verify_nat.py` (new), ROADMAP 1.5 and `docs/PREMISES.md` P2.

The first run found a real defect. When the Scheduler stopped, Zenoh was still
dialling the node's peer locators behind the NAT, and `session.close()` timed out.
`ZenohRouter.stop()` raised, which aborted the lifespan before the SQLite store was
closed. It now logs `zenoh_router_close_failed` and carries on. Only zenoh's own
error is tolerated this way
(`packages/scheduler/tests/test_shutdown_survives_a_stuck_mesh.py`).
Spec: `specs/a-node-behind-nat-serves-a-request.md`.
