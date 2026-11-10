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
- **`/metrics` is unchanged.** It stays on the fleet token so
  `scripts/watch_scheduler.py` keeps working; it reports aggregate counters, not
  per-node records. A node can still read fleet-wide totals.
- **`GET /nodes` and `GET /nodes/{id}` are unchanged.** Nodes and the gateway path use
  them, and the website does not.

## What changes in the code

- `scheduler.api.auth.verify_operator_read`, and `_matches` moved there from
  `scheduler.api.nodes` (still importable from it).
- The telemetry router, `/status`, and the three usage-router reads take it as a
  dependency, alongside `verify_auth_token`.
- `packages/scheduler/tests/test_dashboard_reads_need_operator.py`: fleet token only,
  a wrong operator token, and an unset operator token are 403; the operator token
  without the fleet token is 401; both together are 200.
- `packages/website/src/app/api/{status,telemetry/all,usage}/route.ts` send
  `X-Operator-Token` from `SCHEDULER_OPERATOR_TOKEN`; their tests check it is sent,
  not leaked, and not sent on the inference POST.
- `docs/OPERATING.md` documents the variable.
