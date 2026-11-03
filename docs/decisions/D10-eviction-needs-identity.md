# D10 — Who may remove a node?

*2026-11-01. Found by the repository audit (finding M-f0c704d41e).*

## Question

`DELETE /nodes/{id}` was guarded only by the fleet token. D9 established that the
fleet token proves *admission*, not *identity*, and that every admitted node holds
it. So any node could evict any other node, and nothing in the request said who was
asking.

## Decision

Removing a node needs one of two proofs, on top of the fleet token:

1. **The node's own credential** (`X-Node-Credential`, the per-node secret recorded
   at registration). This is graceful shutdown. The node client already sends the
   header on every request, so no node change was needed.
2. **The operator's token** (`X-Operator-Token`, matching the new
   `SCHEDULER_OPERATOR_TOKEN`). This is eviction, the operator's enforcement lever in
   `ACCEPTABLE_USE.md`.

An unset operator token turns operator eviction **off**. It fails closed, like
every other unset credential in this codebase.

## What it costs

- **A third secret.** Operators who want to evict must set `SCHEDULER_OPERATOR_TOKEN`
  and keep it off every node. An operator who copies it into a node's `.env` has
  rebuilt the original hole.
- **Eviction is off until configured.** An existing deployment upgrading loses the
  ability to evict by fleet token alone. Rotating the fleet token remains available.
- **Credential-rotation recovery needs it too.** A node whose credential rotated while
  its record survived recovers by having the record removed and registering fresh;
  removing it is now an operator action, so it also needs `SCHEDULER_OPERATOR_TOKEN`.
- **This still does not defend against a malicious operator** (D9's caveat holds).

## What changes in the code

- `scheduler.core.config.Settings.operator_token`; blank is normalised to unset.
- `scheduler.api.nodes.unregister_node` requires one of the two proofs, compared in
  constant time; an absent or empty secret never matches.
- `packages/scheduler/tests/api/test_unregister_needs_identity.py` pins it: another
  node's credential, the fleet token alone, a wrong or unconfigured operator token
  are refused; the node itself and the configured operator are allowed.

## Revised 2026-11-03 — the operator token also guards credential issuance

The same reasoning applied to `POST /v1/credentials`. ROADMAP 3.1 guarded it with the
fleet token when that token meant "the operator"; since D9 every node holds it, so any
node could mint requester JWTs for any tenant (audit finding M-a24d6f3b97). Issuance
now requires `X-Operator-Token` as well; unset, it is off. The same audit also found
`POST /heartbeat` and `PUT /nodes/{id}/models` trusting the fleet token for *which*
node was speaking; those now require that node's recorded credential.
