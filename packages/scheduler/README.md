# Public Intelligence Scheduler

**In active development.** The plan of record is the "Finish line — v1.1.0" section of
[`ROADMAP.md`](../../ROADMAP.md); the root [`README.md`](../../README.md) says what works,
what does not yet, and the open risks.

The Scheduler is the control plane. It maintains a registry of compute nodes, receives
heartbeats over an authenticated Zenoh mesh, matchmakes requests to a node that has the
requested model, dispatches over the mesh (which is how a node behind NAT is reachable),
and exposes an OpenAI-compatible gateway. The mesh path has not been tested across a
real NAT; see "A proven real-NAT path" below.

It does not run inference itself — model execution belongs to the Node. It matches,
dispatches, meters, and accounts.

Part of the **`public-intelligence` monorepo** (the Scheduler, Node, and Website were
merged into `packages/` on 2026-08-04). This document describes `packages/scheduler`.

---

## Demo

A walkthrough of the first working prototype is available on YouTube:
[Public Intelligence v1 Demo](https://www.youtube.com/watch?v=cGDWpOArB5I)

This video demonstrates the end-to-end integration of the Website, Scheduler (showing the current v1 implementation), Node, registration, heartbeats, and local inference.

---

## Current Features

- Node registration and unregistration, admission-controlled (invite codes, decision D4)
- Two-secret registration (decision D9): a shared admission token, and each node's own
  credential stored separately and used to verify that node's mesh envelopes
- Heartbeats and telemetry over an authenticated Zenoh mesh
- Matchmaking to a node that actually advertises the requested model
- Dispatch over the mesh, with HTTP as a fallback
- OpenAI-compatible gateway (`/v1/chat/completions`, `/v1/models`) behind RS256 JWT auth
- Persistent store (SQLite): registry, credentials, credit ledger, usage meter, invites
- Usage metering that never records prompt or completion text
- Route-inventory ratchet: an unguarded route fails the build
- Comprehensive test suite; one gate (`scripts/verify.sh`) for lint, types, tests,
  security, and a real installer run

---

## Architecture

```text
               Client

                  │

                  ▼

            Scheduler API

                  │

                  ▼

          Scheduling Algorithm

                  │

                  ▼

            Node Registry

                  ▲

      Registration / Heartbeats

                  │

                  ▼

                 Nodes
```

---

## Running

Configure it once, from the repository root. This writes `packages/scheduler/.env`
with a fleet token, an operator token, the signing keypair's paths and the database
path, and prints the next steps:

```bash
.venv/bin/python scripts/setup_coordinator.py
```

Then start it from this directory, so that file is read:

```bash
cd packages/scheduler && ../../.venv/bin/python -m scheduler.main
```

`--host` and `--port` override `SCHEDULER_HOST` and `SCHEDULER_PORT` (default
`0.0.0.0:8000`). `uvicorn scheduler.main:app` works too.

---

## Version

`pyproject.toml` declares **`1.0.0`**. The last release tag is **`v1.0.1`** — the two do
not match. That discrepancy is recorded rather than papered over in the root
[`README.md`](../../README.md); the version-parity ratchet compares the four packages to
each other, never to the tag that names them.

---

## Not finished yet

Request routing, mesh dispatch and
OpenAI-compatible serving all shipped. What did not, and was never pretended to (see the
root [`README.md`](../../README.md) and [`docs/PREMISES.md`](../../docs/PREMISES.md)):

- **A real ISP's NAT.** On 2026-12-09 a node behind a kernel NAT (Linux network
  namespaces, MASQUERADE, inbound dropped) served a request over the mesh, and the gate
  re-runs that check (`scripts/verify_nat.py`,
  [D24](../../docs/decisions/D24-what-counts-as-crossing-a-nat.md)). A consumer router or
  an ISP's carrier-grade NAT has not been crossed yet (`ROADMAP.md`, 1.5).
- **Split / distributed inference** (sharding one model across nodes). Cut from v1; the
  gateway answers `501`, it does not fabricate a completion. It used to answer `200` with
  text from a toy engine.
- **`/v1/batch`.** Authenticated and tenant-scoped, because those were real fixes to a
  real hole — but it answers `501` and dispatches nothing.
- **Any payout / marketplace.** Credits are an accounting unit, not a currency
  ([D2](../../docs/decisions/D2-economics.md)).
- **Execution integrity beyond admission control.** Canaries catch a host running *no*
  model; nothing catches one running the *wrong* one.
- **Revocable tokens, content filtering, real quotas, or backups.** None of these exist.
  JWTs are stateless by design; the mitigations are a TTL cap and key rotation.

---

## Related components

Part of the `public-intelligence` monorepo: `packages/node` (host agent) and
`packages/website` (dashboard). The pre-monorepo standalone repositories are archived
and tagged `pre-monorepo-2026-08-04`.

---

## License

Apache 2.0