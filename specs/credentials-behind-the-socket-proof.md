# Spec: the website's secrets sit behind the socket proof (capability design)

## What this does

The independent verifier returned FAIL on the route-proof AST ratchet
(`specs/routes-check-the-socket-proof.md`): the behaviour was right, but the
static check could be passed by a `route.js`, a nested function declared after the
guard, an `export { x } from` re-export, or any spelling of `process.env` other
than the literal one. Instead of modelling more syntax, one module now holds every
secret, and its getters check the request's socket proof themselves. The ratchet
becomes two checks that have no syntax to model: no other file names a secret,
and no other file reaches the environment as a whole. Amends D18 item 6.

## Done looks like

- [ ] `packages/website/src/lib/credentials.server.ts` is the only website file
      containing `SCHEDULER_NETWORK_AUTH_TOKEN`, `SCHEDULER_OPERATOR_TOKEN`,
      `NODE_AUTH_TOKEN` or `SCHEDULER_PLAYGROUND_JWT` (test files excepted). Its
      getters take the `Request` and throw `NoSocketProof` without a valid proof;
      it refuses to load in a browser.
- [ ] Every route gets credentials only through those getters;
      `playgroundCredential(request)` asks them before its cache.
- [ ] `src/credential-boundary.test.ts`: (a) secret names and `_`-aligned
      fragments, every file and extension under `src/` plus root files; (b) raw
      environment access outside `credentials.server.ts`, `server.mjs`,
      `dashboard-exposure.mjs`; (c) no `"use client"` module reaches the module;
      (d) no shipped file imports a test file or a computed specifier.
- [ ] Each verifier bypass, and a `route.js` reading a secret, planted in a copy
      of the real source, turns those checks red.
- [ ] `src/lib/credentials.server.test.ts`: every getter throws without a proof.
- [ ] `routes-refuse-without-proof.test.ts` still calls every route directly with
      no proof and sees nothing forwarded, and fails if a route file of any
      extension is not in its table.
- [ ] D18 describes the capability design.

## Out of scope

- A name split inside a segment, re-cased at run time or built from char codes
  (accepted residual under D14; see the D18 amendment).
- The `server-only` npm package: not a dependency; a runtime guard plus check (c).

## Verification

```
./scripts/verify.sh
```
