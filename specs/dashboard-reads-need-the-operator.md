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

- [ ] Extension (verifier FAIL, 2026-11-10): `GET /nodes`, `GET /nodes/{id}` and
      `/metrics` need the operator token too — same test file, red before; every
      caller sends it (`scripts/watch_scheduler.py` from `SCHEDULER_OPERATOR_TOKEN`
      or `--operator-token`, `packages/node/examples/demo.py`, the CI compose job);
      the operator-guarded route set is pinned by
      `test_read_surface_auth.py::test_operator_routes_keep_the_operator_guard`.

## Out of scope

- A node-scoped peer listing: no node reads `GET /nodes` (D11, "Extension").
- Per-host self-service reads with `X-Node-Credential` (no caller exists).

## Verification

```
./scripts/verify.sh
```

## Notes / open questions

- The website holds the operator secret; see D11 "What it costs".
