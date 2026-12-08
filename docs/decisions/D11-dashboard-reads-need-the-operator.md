# D11 — Who may read the dashboard?

*2026-11-10. Delegated by the owner; found by the repository audit (findings
M-642ca0b9d6, M-e46b9782dd, M-b410ca7d39, M-9522e4072b, M-414fefde62).*

## Question

The read endpoints the dashboard uses — `/status`, `/nodes/telemetry`,
`/nodes/{id}/telemetry`, `/usage`, `/nodes/{id}/usage`, `/nodes/canary` — were
guarded only by the fleet token. D9 established that every admitted node holds it.
So any node could read every other node's hostnames, live metrics, served requests,
credit balance and canary evidence, and nothing in the request said who was asking.

## Decision

These reads need **the operator's token** (`X-Operator-Token`, matching
`SCHEDULER_OPERATOR_TOKEN`) on top of the fleet token — the same check, compared in
constant time, that D10 put on eviction and issuance. An unset operator token refuses
every caller; there is no fallback to the fleet token.

The website's proxy runs server-side, so it holds the operator token in a server-only
environment variable (`SCHEDULER_OPERATOR_TOKEN`, never `NEXT_PUBLIC_*`) and sends it
on those reads. The browser never sees it.

Per-node self-service — a host reading only its own usage with its own
`X-Node-Credential` — was considered and not chosen: the website has no per-host
login, so nothing would call it, and an unused authorisation path is an untested one.

## What it costs

- **The dashboard is dark until configured.** A deployment upgrading without setting
  `SCHEDULER_OPERATOR_TOKEN` on both the Scheduler and the website gets 403s on the
  status, telemetry and usage pages.
- **The website now holds the operator's secret.** Whoever controls the website host
  can evict nodes and mint requester credentials. That was already nearly true (it
  held the fleet token); it is now exactly true, and it is the reason the website must
  stay server-side-only for this variable.
- **`GET /nodes`, `GET /nodes/{id}` and `/metrics` need it too** (extension below).
  The operator's tools have to send it: `scripts/watch_scheduler.py` reads
  `SCHEDULER_OPERATOR_TOKEN` (or `--operator-token`), and so does
  `packages/node/examples/demo.py`. A node can no longer read fleet-wide totals.

## Extension: the inventory and `/metrics` (2026-11-10)

The first version left three routes on the fleet token, and the reasons it gave were
wrong. The independent verifier found both:

- It said `/metrics` "reports aggregate counters, not per-node records". It does not:
  `requests_by_node_in_window` counts served requests **per node**, which is exactly
  the per-node usage this decision moved behind the operator token.
- It said "nodes and the gateway path use" `GET /nodes` and `GET /nodes/{id}`. **They
  do not.** A grep of every caller found none in `packages/node/src`, none in the
  Scheduler's own gateway or dispatch (they read the registry in-process), none in
  the installers and none in the website. The callers were the operator's: the node
  demo script, the CI compose job, `docker-compose.test.yml`'s instructions, and tests.
  These routes return every node's hostname, IP, region, GPU and catalogue — the
  inventory D11's own reasoning says a node must not read.

So all three take `verify_operator_read` alongside `verify_auth_token`. No node needs
a peer listing — mesh dispatch is the Scheduler's, and a node only ever talks to its
own records (`/nodes/register`, `PUT /nodes/{id}/models`, `DELETE /nodes/{id}`) — so
there is no narrow node path to keep. If one is ever needed it should return the
caller's own record keyed on `X-Node-Credential`, not the fleet.

`packages/scheduler/tests/test_read_surface_auth.py::test_operator_routes_keep_the_operator_guard`
pins the full set of operator-guarded routes, so a route downgraded to the fleet token
alone fails the ratchet; the unguarded-route ratchet could not see that.

## What changes in the code

- `scheduler.api.auth.verify_operator_read`, and `_matches` moved there from
  `scheduler.api.nodes` (still importable from it).
- The telemetry router, `/status`, the three usage-router reads, `GET /nodes`,
  `GET /nodes/{id}` and `/metrics` take it as a dependency, alongside
  `verify_auth_token`.
- `packages/scheduler/tests/test_dashboard_reads_need_operator.py`: fleet token only,
  a wrong operator token, and an unset operator token are 403; the operator token
  without the fleet token is 401; both together are 200.
- `packages/website/src/app/api/{status,telemetry/all,usage}/route.ts` send
  `X-Operator-Token` from `SCHEDULER_OPERATOR_TOKEN`; their tests check it is sent,
  not leaked, and not sent on the inference POST.
- `docs/OPERATING.md` documents the variable.
