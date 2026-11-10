# Spec: dashboard reads need the operator token (D11)

## What this does

The Scheduler's dashboard reads stop answering anyone who only holds the fleet token,
which every node has. They now also need the operator's `X-Operator-Token`; the
website's server-side proxy sends it from a server-only env var.

## Done looks like

- [ ] `/status`, `/nodes/telemetry`, `/nodes/{id}/telemetry`, `/usage`,
      `/nodes/{id}/usage`, `/nodes/canary` return 403 with the fleet token alone, with a
      wrong operator token, and when `SCHEDULER_OPERATOR_TOKEN` is unset; 401 without
      the fleet token; 200 with both —
      `packages/scheduler/tests/test_dashboard_reads_need_operator.py`, red before.
- [ ] The website proxies for those reads send `X-Operator-Token` from
      `SCHEDULER_OPERATOR_TOKEN`, never return it, and omit it when unset; the
      inference POST does not send it — `packages/website/src/app/api/*/route.test.ts`.
- [ ] `docs/OPERATING.md` names the variable and warns against `NEXT_PUBLIC_*`.
- [ ] Decision record `docs/decisions/D11-dashboard-reads-need-the-operator.md`.

## Out of scope

- `/metrics` (aggregate, used by `scripts/watch_scheduler.py`) stays on the fleet token.
- `GET /nodes`, `GET /nodes/{id}` are unchanged.
- Per-host self-service reads with `X-Node-Credential` (no caller exists).

## Verification

```
./scripts/verify.sh
```

## Notes / open questions

- The website holds the operator secret; see D11 "What it costs".
