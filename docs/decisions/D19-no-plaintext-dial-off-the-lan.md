# D19 — May the Scheduler dial a node over plain HTTP?

*2026-11-24. Decided in an agent session, under the owner's standing delegation of
design questions; found by the repository audit (finding M-f55f76a706).*

*Numbered D15 until 2026-11-24. It was renumbered to D19 because D15–D18 are taken
on the parallel `dev/v1-completion` branch; older ledger rows and commit messages
that say "D15" about the plaintext dial mean this record.*

## Question

When the mesh yields nothing, the Scheduler falls back to `http://<ip_address>:<port>/infer`
(`core/node_dispatch.py`). That request carries the node's credential in
`X-Network-Auth-Token` and the requester's prompt, in plaintext. `ip_address` is what the
node registered. D12 stopped the node sending its credential over plain HTTP off the local
network. Nothing stopped the Scheduler doing the same in the other direction.

## Decision

The Scheduler refuses the HTTP dial, before any request is built, when the node's address
is off the local network. "Local" is D12's definition exactly, and both services now read it
from one copy, `pi_shared.locality.host_is_local`. The request fails with 502 and a message
saying the node is not reachable over the mesh. A node off the LAN is reached over the
mesh, which was always the path for it (ROADMAP 1.1). There is no opt-out flag, for D12's
reason.

## What it costs

- **A remote node with an open inbound port and no mesh session cannot be dialled.**
  Before, it could, over plaintext. Such a node has to hold its Zenoh session, which it
  does by default, or sit on the Scheduler's LAN.
- **Tailscale and other CGNAT addresses (`100.64.0.0/10`) are refused.** They route
  across networks the operator does not own, so D12 leaves them out of "local" and the
  dial treats a node registered at `100.x.y.z` like a public address. An operator can
  still reach such a node: through the mesh. The node holds its Zenoh session to the
  router (which may itself be reached over the tailnet), and dispatch goes over that
  session; only the plain-HTTP fallback is refused.
- **Name-based trust is D12's heuristic.** A dotted LAN name that is not `.local`
  (`gpu.lan`) is judged non-local and refused. Register an address or a single-label
  name instead.
- **TLS to nodes is still not offered.** Making the fallback HTTPS would need node
  certificates, which v1 does not have. Refusing is the fail-closed answer until then.

## What changes in the code

- `packages/shared/src/pi_shared/locality.py` holds `host_is_local`, moved from
  `node.core.configuration` (which keeps `_host_is_local` as an alias).
- `scheduler.core.node_dispatch.node_infer_url` raises `NodeDispatchError(502)` for a
  non-local address, so both HTTP paths (`_http_infer_once` and the streaming open)
  refuse before a client exists.
- Pinned by `packages/scheduler/tests/test_node_address_is_an_address.py`: public
  addresses and names are refused, local ones still dialled, and no request is sent.
