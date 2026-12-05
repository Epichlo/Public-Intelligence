# Spec: a host reads its own requests and credits

## What this does

A host who is not the operator can open their dashboard and see what their machine
served and what it contributed. Today the "Contributed" panel needs the operator
token, which a host must not hold, so every installed host sees "not authorised".
The node now asks the Scheduler for its own figures with its own credential and the
dashboard reads them from the node. The panel also lists the recent requests.

Decision: [D15](../docs/decisions/D15-a-host-reads-its-own-contribution.md).

## Done looks like

- [x] `GET /nodes/{id}/contribution` on the Scheduler answers 200 to the fleet token
      plus that node's `X-Node-Credential`, with credits, windowed totals and the
      recent requests. `packages/scheduler/tests/test_host_reads_its_own_contribution.py`.
- [x] It answers 403 to another node's credential, to no credential, to an unknown
      node id, and to a node whose stored credential is the fleet token; and 401
      without the fleet token. Same file.
- [x] Its records carry no `tenant_id`. Same file.
- [x] `GET /nodes/{id}/usage` still needs the operator token. Existing
      `test_dashboard_reads_need_operator.py`, unchanged.
- [x] The node's `GET /api/v1/node/contribution` needs the node's control token and
      relays the Scheduler's answer; a Scheduler it cannot reach, or one that refuses,
      is a 502 naming the Scheduler's status. `packages/node/tests/test_contribution_relay.py`.
- [x] The website's `/api/node/contribution` proxies to the node with
      `NODE_AUTH_TOKEN` and the panel reads it. It never sends the operator token.
      `packages/website/src/app/api/node/contribution/route.test.ts`.
- [x] The panel lists recent requests: model, tokens out, time, failed or not.
      `packages/website/src/components/contribution-summary.test.ts` (the parsing and
      the age formatting; the rendered table is not tested, there is no jsdom here).
- [x] `scripts/verify_walkthrough.py` step 5 passes against real processes.

## Out of scope

- A per-host login on the website. The dashboard stays a loopback page on the host.
- All-time request totals. Totals stay windowed and labelled, as on `/nodes/{id}/usage`.
- Showing the host which tenant sent a request.
- `install.ps1`: nothing in it changes, the node reads settings it already has.

## Verification

```
.venv/bin/python -m pytest packages/scheduler/tests -q
.venv/bin/python -m pytest packages/node/tests -q
(cd packages/website && npm test)
.venv/bin/python scripts/verify_walkthrough.py
./scripts/verify.sh
```

## Notes / open questions

- A node that registered before D9 without its own credential has the fleet token
  stored as its credential. It is refused here, and told to re-register with one,
  because otherwise every fleet-token holder could read it.
