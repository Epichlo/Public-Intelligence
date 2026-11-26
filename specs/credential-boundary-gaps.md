# Spec: close the credential boundary's gaps (D18 item 6, second verifier round)

## What this does

The independent verifier returned FAIL on `specs/credentials-behind-the-socket-proof.md`.
The capability design held; five gaps around it did not. A new secret not yet in
`SECRET_ENV_NAMES` passed every check; root config files were a fixed list, so a
`next.config.js` could inline a secret into the client bundle unseen; `.env` files,
`@next/env` and child processes could read the environment without a name being
written; a getter's `NoSocketProof` surfaced as 502/500 instead of 403; and the gate
needed the network because `next/font/google` downloads fonts at build time.

## Done looks like

- [ ] `src/credential-boundary.test.ts` (e): any code file under `packages/website`
      (outside `node_modules`, `.next`, tests and `credentials.server.ts`) reading an
      env var whose name matches `/(TOKEN|SECRET|KEY|JWT|PASSWORD|CREDENTIAL|PRIVATE)/i`
      fails unless the name is on `NON_SECRET_ENV_NAMES`. In `credentials.server.ts`,
      a literal secret-looking read not in `SECRET_ENV_NAMES`, or any computed read
      other than `process.env[SECRET_ENV_NAMES[...]]`, fails. Planted
      `process.env.SCHEDULER_ADMIN_TOKEN` goes red in a route, in `server.mjs`, in a
      file outside `src/`, and in the credential module.
- [ ] Root files are globbed: `next.config.*`, `middleware.*`, `instrumentation.*`,
      `postcss.config.*`, `tailwind.config.*`, `*.config.*` (plus `server.mjs`). Any
      of them setting `env:` or `publicRuntimeConfig` with a secret-looking name, a
      spread, a computed key or a non-literal value fails; (a) covers listed names.
      Planted `next.config.js` / `next.config.mjs` cases go red. D18 describes the
      scan exactly.
- [ ] (f) outside the credential module: `readFileSync`/`readFile`/`createReadStream`
      of a path literal containing `.env`; importing `@next/env` (or `dotenv`); calling
      `loadEnvConfig`; a `child_process` call passing `process.env`/`env`, or passing
      no `env` option (which inherits the whole environment). Each planted case goes
      red. D18 states what (a) prevents and lists the residuals: fragments,
      character codes, dynamic `require`.
- [ ] `NoSocketProof` thrown by a getter becomes 403 in every credentialed route via
      one helper in `socket-proof-gate.ts`. `routes-refuse-without-proof.test.ts`
      mocks `refuseWithoutSocketProof` away (the early return removed) and every
      route still answers 403 and forwards nothing.
- [ ] Fonts are vendored under `src/app/fonts/` with their OFL licence files and
      loaded with `next/font/local`; a cold `next build` with `HTTPS_PROXY` pointed at
      an unreachable host succeeds; a test fails if `next/font/google` is imported.

## Out of scope

- A hostile author (D14): names built from fragments or char codes, dynamic `require`,
  a `.env` path assembled at run time. Accepted residuals, stated in D18.
- Subsets other than latin. The Google build already shipped only latin.

## Verification

```
./scripts/verify.sh
```
