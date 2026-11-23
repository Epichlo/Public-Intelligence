# D17 — Where does the playground's credential come from?

*2026-11-17. Decided during the v1 completion work; replaces one line of
`specs/coordinator-configures-the-dashboard.md`. An earlier draft of this record
(never committed) had setup mint a 30-day token into `.env.local`; it is rejected
below.*

## Question

The dashboard's playground sends chat requests through a server-side route,
`/api/chat/completions`. If the visitor types no token, the route falls back to
`SCHEDULER_PLAYGROUND_JWT`. Nothing set that variable, so on a freshly set-up
coordinator the playground answered 401 until the operator ran `mint_token.py` and
pasted a token into `.env.local` by hand, and again whenever it expired.

## Threat model

The playground runs in a browser; the credential must not. What is being defended:

1. **The browser and anything that reads it** (extensions, XSS, a shared screen,
   devtools). Defence: the credential never leaves the website's server process.
   It is not a `NEXT_PUBLIC_*` variable, it is not in any response body or header
   the route returns, and the playground page does not know it exists.
2. **Anyone else who can reach the dashboard's port.** *Amended by
   [D18](D18-the-dashboard-trusts-its-socket-not-its-headers.md).* This first said
   the fallback was spent only on a request that was "loopback by Host, Origin and
   Referer". The client writes those headers; a LAN peer sending
   `Host: localhost` was handed the token. Defence now: the dashboard binds
   127.0.0.1 (`server.mjs`), so the port is unreachable from the network; the
   fallback is spent only when the recorded bind is loopback and
   `DASHBOARD_ALLOW_REMOTE` is unset; and `server.mjs` refuses credentialed paths to
   non-loopback socket peers. In remote mode the fallback is disabled outright and
   visitors must bring their own token.
3. **A web page in the operator's own browser** aiming a `fetch` at
   `localhost:3000`. Defence: the Origin/Referer check, which remains as a CSRF
   check on a dashboard that is already loopback-only. It is not an access control.
4. **A leaked token** (logs, a crash dump, a copied file). Defence: lifetime. The
   token lives **one hour**, exists only in the process's memory, and is never
   written to disk, so there is no file to copy and a leak expires on its own.
   There is no revocation list (`api/credentials.py`), which is why the lifetime
   is the control that matters.
5. **Mistaking playground traffic for a developer's, or letting it run away.**
   The token is for a fixed tenant, `playground`, so the Scheduler's per-tenant
   rate limiter and meter treat it as one requester, separate from every
   developer. The route also caps `max_tokens` at 1024 on fallback requests, so
   the operator's identity cannot be asked for unbounded generations. *Corrected
   2026-11-23:* until then the cap stopped at the Scheduler, which accepted
   `max_tokens` and forwarded it nowhere, so this sentence was false. The Scheduler
   now sends it to the node on both transports (signed into the mesh request,
   PROTOCOL_VERSION 3) and the node passes it to Ollama as `options.num_predict`.
   `tests/test_openai_sdk.py` sees it arrive at the stand-in Ollama.

Not defended: a process running as the operator's user on the operator's machine.
It can read `.env.local`, which holds the fleet token and the operator token
(D10, D11), and with those it can do far more than spend a playground request.

## Decision

**The dashboard's server obtains the playground credential itself, on demand,
from the Scheduler's own issuance endpoint (`POST /v1/credentials`), using the
operator token `.env.local` already holds (F7). It asks for tenant `playground`,
subject `dashboard-playground`, one hour. It keeps the token in memory, reuses it
until ten minutes before expiry, and asks again after that.**

- Nothing new is stored. Setup already writes `SCHEDULER_URL`, the fleet token and
  the operator token to `.env.local`; that is enough.
- Nothing expires on the operator. There is no renewal command because there is
  nothing to renew.
- The website never holds the signing key. It holds the operator token, which can
  already issue a credential for any tenant by `curl`; the route only ever asks
  for `playground`, so the code adds no capability the file did not already grant.
- An explicitly set `SCHEDULER_PLAYGROUND_JWT` still wins, so an operator who
  wants a different identity, or no issuance call, can have it. With neither,
  the route refuses (401) as before. A host's `.env.local` has no operator token
  (D10), so on a host the fallback does not exist: fail closed.
- The request body is one JSON file,
  `packages/website/src/lib/playground-credential-request.json`, which the route
  imports and a root test posts to the Scheduler's real app, so the two cannot
  drift silently.

### Rejected

- **Setup mints a 30-day token into `.env.local`.** It works, but it is a
  long-lived bearer credential at rest in a file, it expires silently after a
  month with nothing but a printed date as warning, and it can only be taken back
  by rotating the signing key, which invalidates every developer's token too.
- **A signing key in the website.** A dashboard that can sign can sign for any
  tenant with no Scheduler in the loop and no log line; it turns a proxy into an
  issuer.
- **Sending the token to the page** to put in its token field. Defeats (1).

## What it costs

- **Every hour, one issuance call** and one `credential_issued` log line on the
  Scheduler. Cheap; the log line is the audit trail of the playground's identity.
- **The playground depends on the Scheduler's signing key being configured.**
  Without `SCHEDULER_JWT_PRIVATE_KEY_PATH` issuance answers 503, and the route
  answers 502 saying it could not obtain the credential. Setup configures it.
- **Each dashboard process mints its own token.** Two dashboards are two tokens
  for the same tenant; they share its rate limit. Harmless.
- **A leaked token is live for up to an hour.** That is the whole revocation story.
- **The operator token is used for one more thing.** If the dashboard process is
  compromised, that token was already lost (it reads `/status` and usage with it).
- **Anyone at the operator's keyboard can spend it.** By design: that is the
  operator.

## What changes in the code

- `packages/website/src/lib/playground-credential.ts` and its JSON request body.
- `packages/website/src/app/api/chat/completions/route.ts`: the fallback is
  loopback-only and capped; `SCHEDULER_PLAYGROUND_JWT` first, then issuance.
- `packages/website/src/middleware.ts`: `playgroundFallbackPermitted` (D18) is
  what the route asks; it was `isLoopbackRequest`, a header check.
- `tests/test_playground_credential_contract.py`: the website's request body,
  posted to the Scheduler's real app, yields a token the gateway accepts.
- `docs/QUICKSTART.md`, `specs/coordinator-configures-the-dashboard.md`.
