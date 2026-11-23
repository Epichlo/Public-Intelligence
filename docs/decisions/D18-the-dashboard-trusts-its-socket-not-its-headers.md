# D18 — How does the dashboard know a request is local?

*2026-11-23. Found by the independent verifier, which returned FAIL on F17. Amends
D17's threat model, items 2 and 3.*

## Question

Every `/api` route in the dashboard is a proxy that attaches a server-side credential:
the fleet token, the operator token, the playground credential (D17), the node's
control token. None of them authenticates the visitor. `middleware.ts` restricted them
to "loopback visitors", and decided who was a loopback visitor from the `Host`,
`Origin` and `Referer` headers.

The client writes all three. The verifier ran `next dev` on 0.0.0.0, connected from
the LAN address with `Host: localhost:<port>` and no `Origin`, and got 200. The
Scheduler received the minted playground Bearer token. The same check gated the
contribution relay (D15), host control and every operator read, so the whole dashboard
API was open to anyone on the network who typed one header.

## Decision

**A header can never prove where a request came from. Only the socket can.**

1. **The dashboard binds 127.0.0.1 by default.** `npm start` and `npm run dev` run
   `packages/website/server.mjs`, not `next`. It listens on 127.0.0.1 unless the
   operator passes `--hostname` or sets `DASHBOARD_HOST`. A loopback-bound port is not
   reachable from the network at all. That is the control.
2. **The bind address, not the headers, decides whether credentials flow.**
   `server.mjs` records what it bound in `PI_DASHBOARD_BIND`. The middleware serves a
   credentialed route only when that record is loopback and `DASHBOARD_ALLOW_REMOTE`
   is unset. With no record (someone ran `next start` directly) nothing is assumed:
   the routes are refused.
3. **Remote mode disables, it never opens.** Bound to a non-loopback address, or with
   `DASHBOARD_ALLOW_REMOTE` set to anything but empty or `0`, every route that
   forwards a server credential answers 403 and the playground credential is never
   spent. The only `/api` path left is the chat proxy, and only for a caller who
   brings their own token. Every read-only host view needs the node's control token
   or the operator's, so none of them stays. The pages are static and still load.
4. **The peer address, where it is visible.** Next's middleware cannot reliably see
   the socket, but `server.mjs` can. It refuses a non-loopback peer every credentialed
   path (after decoding and normalising it) before Next sees the request. This is in
   addition to the bind, never instead of it.
5. **Host, Origin and Referer stay, as a CSRF check only.** On a loopback-bound
   dashboard the operator's own browser can still be aimed at it by a hostile page or
   a DNS-rebinding name. Those headers still refuse that. They never admit anyone.

## What it costs

- **No more "dashboard on the LAN".** An operator who wants to watch the fleet from
  another machine must tunnel (`ssh -L 3000:127.0.0.1:3000`), which keeps the
  connection loopback at the dashboard's end. Remote mode is for pages only.
- **`next start` alone no longer works for the API.** It answers 403 naming
  `server.mjs`. That is deliberate: it is the command that binds every interface.
- **`DASHBOARD_ALLOW_REMOTE=1` changed meaning.** It used to turn the gate off. It now
  turns credentials off. Anyone who relied on the old meaning was exposing
  host control to their network, so the change is the fix.
- **One more file to keep honest.** `server.mjs` and the middleware share
  `src/lib/dashboard-exposure.mjs`, so they cannot disagree about "loopback", and
  `src/dashboard-server.test.ts` drives the launcher over real sockets.
- **A reverse proxy on the same machine is a loopback peer.** Putting one in front
  would make every visitor look local to the socket check. The bind-and-mode check
  still holds if the operator sets `DASHBOARD_ALLOW_REMOTE=1`, which is what a proxied
  deployment must do. This is stated, not enforced.

## What changes in the code

- `packages/website/server.mjs`, and `package.json` `start`/`dev` scripts.
- `packages/website/src/lib/dashboard-exposure.mjs`: bind record, remote mode, path
  normalisation, peer check.
- `packages/website/src/middleware.ts`: exposure first; `isSameOriginLoopbackRequest`
  is the CSRF layer; `playgroundFallbackPermitted` is both.
- `packages/website/src/app/api/chat/completions/route.ts`: the fallback asks
  `playgroundFallbackPermitted`, not the headers.
- Tests: `src/dashboard-server.test.ts` (default bind, LAN peer with forged headers
  over a real socket), `src/middleware.test.ts`, the chat route's tests.
- `docs/QUICKSTART.md`, `packages/website/README.md`, `scripts/setup_coordinator.py`.
