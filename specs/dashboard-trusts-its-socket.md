# Spec: the dashboard trusts its socket, not its headers

## What this does

The independent verifier reached the dashboard's credentialed API from the LAN by
sending `Host: localhost`. After this, the dashboard listens on 127.0.0.1 unless the
operator moves it, credentials flow only when it is bound to loopback, and a
dashboard bound anywhere else disables every route that forwards a host or operator
credential. Decision: [D18](../docs/decisions/D18-the-dashboard-trusts-its-socket-not-its-headers.md).

## Done looks like

- [ ] `npm start` / `npm run dev` run `server.mjs`, which binds 127.0.0.1 with
      nothing configured, and no package script runs `next start`/`next dev` bare.
      (`src/dashboard-server.test.ts`)
- [ ] A loopback-bound dashboard is unreachable from this machine's LAN address;
      a 0.0.0.0-bound one refuses a LAN peer with forged Host/Origin/Referer every
      credentialed path, including encoded and dot-segment spellings, before Next
      sees it. Real sockets. (`src/dashboard-server.test.ts`)
- [ ] The middleware refuses credentialed routes when PI_DASHBOARD_BIND is not
      loopback, is absent, or DASHBOARD_ALLOW_REMOTE is set (any value but empty
      or `0`), whatever the headers. (`src/middleware.test.ts`)
- [ ] The chat route never spends the playground credential in remote mode or
      with no bind record; a caller's own token is still forwarded. (`route.test.ts`)
- [ ] Host/Origin/Referer are consulted only after a loopback bind, as a CSRF check.
- [ ] `setup_coordinator.py` prints the start command and that it binds 127.0.0.1.
      (`tests/test_setup_coordinator_configures_dashboard.py`)
- [ ] D18 written; D17 threat model items 2-3 amended; QUICKSTART and the website
      README say how the dashboard binds and how to reach it remotely (a tunnel).

## Out of scope

- Authentication for a remote dashboard. Remote mode serves no credentials at all;
  a login is a separate feature nobody has asked for.
- A same-machine reverse proxy: every visitor would be a loopback peer. D18 says so;
  the operator must set DASHBOARD_ALLOW_REMOTE=1 behind one. Stated, not enforced.
- The live deploy repo `website-PublicIntelligence`. Inspected read-only; not edited.

## Verification

```
(cd packages/website && npx vitest run src/dashboard-server.test.ts src/middleware.test.ts src/app/api/chat/completions/route.test.ts)
.venv/bin/python -m pytest tests/test_setup_coordinator_configures_dashboard.py -q
./scripts/verify.sh
```

A real `next dev` through `server.mjs` was driven by hand once (0.0.0.0 bind, LAN
peer, forged Host: 403s, no token upstream; default bind: LAN connection refused).
No committed test runs real Next bound off loopback.

## Notes / open questions

- Next 16 middleware cannot see the socket; `server.mjs` is where the peer check lives.
