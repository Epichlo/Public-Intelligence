# Spec: the playground obtains its own short-lived credential

## What this does

After `scripts/setup_coordinator.py`, the operator's playground page can send a
request without anyone minting a token and pasting it into a file. The dashboard's
server asks the Scheduler for a one-hour credential for the tenant `playground`,
using the operator token setup already wrote, keeps it in memory, and renews it
before it expires. The browser never sees it. Only loopback visitors get it.
Decision: [D17](../docs/decisions/D17-the-playgrounds-credential.md).

## Done looks like

- [ ] With no caller token and no `SCHEDULER_PLAYGROUND_JWT`, but with
      `SCHEDULER_OPERATOR_TOKEN` and the fleet token set, the route posts the JSON
      body in `src/lib/playground-credential-request.json` to
      `${SCHEDULER_URL}/v1/credentials` with both headers, and forwards the chat
      request with the returned token. (`route.test.ts`)
- [ ] The token is not in the response the browser gets, success or failure.
- [ ] A second request reuses the cached token; a request ten minutes or less
      before its expiry fetches a new one. Two concurrent first requests issue
      once. (`playground-credential.test.ts`)
- [ ] A non-loopback request gets 401 and nothing is sent upstream, **even with
      `DASHBOARD_ALLOW_REMOTE=1`**. *Amended by D18:* "non-loopback" is decided by
      the bind address and the socket peer, never by Host/Origin/Referer, which
      remain only as a CSRF check. A caller's own
      token is still forwarded for it.
- [ ] Fallback requests have `max_tokens` capped at 1024 (set when absent);
      a caller's own token is forwarded with the body untouched.
- [ ] A failed issuance (Scheduler down, 403, 503) answers 502 naming the
      issuance, never the operator token, and is not cached.
- [ ] Without an operator token the route answers 401 as before (a host's
      dashboard: fail closed).
- [ ] The Scheduler's real app, given the JSON body, issues a token for tenant
      `playground` with a lifetime of at most one hour, which `/v1/models` accepts.
      (`tests/test_playground_credential_contract.py`)
- [ ] `docs/QUICKSTART.md` says the playground works after setup and why.

## Out of scope

- A proxy-side rate limiter. The Scheduler's per-tenant limiter already applies
  to `playground`; a second one in the proxy would be a second answer.
- Telling the visitor that issuance failed because the signing key is missing.
  The 502 says issuance failed and its status; the Scheduler's log says why.
- The playground in a real browser. UNVERIFIED.
- `install.sh`. A host's `.env.local` has no operator token, so no fallback.

## Verification

```
(cd packages/website && npx vitest run src/lib/playground-credential.test.ts src/app/api/chat/completions/route.test.ts src/middleware.test.ts)
.venv/bin/python -m pytest tests/test_playground_credential_contract.py -q
./scripts/verify.sh
```

## Notes / open questions

- `specs/coordinator-configures-the-dashboard.md` listed this as out of scope;
  D17 says why it is now handled without writing anything.
- The audit branch may also add a D17. Re-check `ls docs/decisions` after the merge.
