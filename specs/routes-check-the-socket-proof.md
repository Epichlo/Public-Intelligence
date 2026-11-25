# Spec: every credentialed route checks the socket proof itself

## What this does

D18 made the dashboard's middleware serve credentials only to requests that
`server.mjs` stamped with its in-memory socket proof. Only the chat route also
checked that proof itself; the other eight credential-forwarding routes relied on
the middleware alone, so a matcher mistake or a future Next change that skipped
middleware would hand out the fleet, operator and node tokens. This puts the same
check inside every route, behind one shared helper, and adds a ratchet so a new
route cannot skip it.

It also makes the LAN-peer process tests impossible to skip silently: when a runner
has no LAN address, the gate's `skipped` list says so.

## Done looks like

- [ ] `src/lib/socket-proof-gate.ts` is the one helper: `refuseWithoutSocketProof`
      (403 unless proof valid, remote mode off and same-origin; fails closed on any
      exception) and `socketProofHolds` (the same decision as a boolean, for chat).
      The constant-time compare stays in `socketProofValid` (`timingSafeEqual`).
- [ ] Every exported handler under `src/app/api/` that reads a secret env var or
      calls a credential helper calls one of the two before the first such use.
- [ ] (Superseded by specs/credentials-behind-the-socket-proof.md.) `src/app/api/route-proof-inventory.test.ts` parses every `route.ts` with the
      TypeScript compiler, follows its imports to find credential helpers, and fails
      on any handler that touches a credential before the proof call, any credential
      use outside an exported handler, and an inventory that finds no routes.
- [ ] Removing the call from one route turns the ratchet red (observed by hand).
- [ ] `src/app/api/routes-refuse-without-proof.test.ts` calls each handler directly,
      no middleware, no proof header, with secrets set, and observes no upstream
      fetch carrying any of them.
- [ ] D18 says the routes enforce the proof themselves as a second layer.
- [ ] A LAN-peer test that cannot run prints its reason and appears in the gate
      receipt's `skipped` list as `UNVERIFIED: website test ...`.

## Out of scope

- Changing what counts as "local" (D18 holds unchanged).
- Running the LAN checks on a loopback alias: 127.0.0.2 is loopback, so it does not
  model a LAN peer. A runner without a LAN interface reports the skip instead.

## Verification

```
./scripts/verify.sh
```

## Notes / open questions

- `nodeAuthHint` only reads whether NODE_AUTH_TOKEN is set; it is still treated as a
  credential helper, because the ratchet errs toward demanding the check.
