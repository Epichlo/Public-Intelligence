# D15 — May a host read its own usage?

*2026-11-12. Decided during the v1 completion work; revises one paragraph of D11.*

## Question

The Definition of Done says a host "sees the request in their dashboard and their
credit balance increases". D11 put every usage read behind the operator's token, and
D10 says that token stays off every node. The installer, correctly, never writes it
to a host. So the dashboard's "Contributed" panel answered "not authorised" on every
host that is not also the operator, which is every host the walkthrough is about.

D11 considered a per-node read and declined it: "the website has no per-host login,
so nothing would call it, and an unused authorisation path is an untested one."

## Decision

**A node may read its own contribution, and only its own, with its own credential.**

- The Scheduler serves `GET /nodes/{node_id}/contribution`. It needs the fleet token
  and the `X-Node-Credential` that node registered with, compared in constant time.
- The caller D11 could not find is the node itself. The node's control API serves
  `GET /api/v1/node/contribution`, behind the node's own control token, and relays
  the Scheduler's answer. The host's dashboard already talks to that API with that
  token, so the website needs no login and never holds a Scheduler secret for this.
- The answer omits `tenant_id`. Which tenant sent a request is the operator's data.

Everything else in D11 stands. `/nodes/{id}/usage`, `/usage` and `/metrics` still
need the operator token, and the fleet-wide reads have no node path.

## What it costs

- **One more route that authorises by a stored credential.** It fails closed: an
  unknown node, a missing credential and a wrong one all answer the same 403, so the
  route does not say which node ids exist.
- **A node registered without its own credential cannot use it.** Its stored
  credential is the fleet token (D9's legacy path), which every node holds. Honouring
  it would hand each such node's figures to the whole fleet, so it is refused with a
  message saying to re-register with a credential.
- **A host learns its own request history from the Scheduler.** It could already
  count the requests it served; the credit balance is the new information, and it is
  the host's own.

## What changes in the code

- `scheduler.api.usage.node_contribution`, tested in
  `packages/scheduler/tests/test_host_reads_its_own_contribution.py`.
- `SchedulerClient.contribution` and `GET /api/v1/node/contribution` on the node.
- `packages/website/src/app/api/node/contribution/route.ts`; `ContributionSummary`
  reads it instead of `/api/usage?node=`.
- `scripts/verify_walkthrough.py` step 5 reads the figures the way a host does and
  checks that a wrong credential is refused.
