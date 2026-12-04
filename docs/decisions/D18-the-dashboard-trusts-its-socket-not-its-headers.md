# D18 — How does the dashboard know a request is local?

*2026-11-23. Found by the independent verifier, which returned FAIL on F17. Amends
D17's threat model, items 2 and 3. Amended 2026-11-24 (item 2): the bind record in
the environment was itself forgeable; see "Amendment" below.*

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

**A header can never prove where a request came from, and neither can the
environment. Only the socket can.**

1. **The dashboard binds 127.0.0.1 by default.** `npm start` and `npm run dev` run
   `packages/website/server.mjs`, not `next`. It listens on 127.0.0.1 unless the
   operator passes `--hostname` or sets `DASHBOARD_HOST`. A loopback-bound port is not
   reachable from the network at all. That is the control.
2. **Proof that `server.mjs` checked this request's socket, not the headers and not
   the environment, decides whether credentials flow.** At start `server.mjs`
   generates a 256-bit secret with `crypto.randomBytes` and keeps it in process
   memory only (a registered symbol on `globalThis`; never the environment, disk or a
   log). For every request it strips any client copy of `x-pi-dashboard-socket-proof`,
   then adds the header carrying the secret only when the bind is loopback,
   `DASHBOARD_ALLOW_REMOTE` is unset and the socket peer is loopback. The middleware
   and the chat route serve credentials only to a request whose header matches that
   secret, compared in constant time. Under a bare `next start` or `next dev` no
   secret exists, so nothing credentialed is served whatever the environment says.
   `PI_DASHBOARD_BIND` is still written, as information; nothing reads it to decide.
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
6. **Every credentialed route enforces the proof itself, as a second layer, and
   no code can reach a secret without a proved request.** The middleware is the
   first gate, not the only one. Each handler under `src/app/api/` returns early on
   `refuseWithoutSocketProof(request)` from `src/lib/socket-proof-gate.ts` (403
   unless items 2 and 5 both hold), or in the chat route asks `socketProofHolds`
   around the playground fallback. Behind that early return is the capability
   design (amended 2026-11-25, below): `src/lib/credentials.server.ts` is the only
   module in the website that reads a secret, and every getter it exports takes
   the `Request` and calls `socketProofHolds` itself, throwing `NoSocketProof`
   without one. A route that dropped its early return, a helper that read a token
   before the check, or a middleware matcher that missed a path gets an exception,
   not the fleet, operator, node or playground credential. Every route maps that
   exception to the same 403 the early return gives, through
   `refusalForNoSocketProof` in `socket-proof-gate.ts` (amended 2026-11-26: seven
   routes answered 502 and `/api/status` an unhandled 500).
   `src/credential-boundary.test.ts` fails when any other file names a secret
   variable or reaches the environment as a whole;
   `src/lib/credentials.server.test.ts` calls every getter without a proof;
   `src/app/api/routes-refuse-without-proof.test.ts` calls each handler directly,
   without middleware or proof, observes nothing forwarded, and fails if a route
   file of any extension is missing from its table; it also mocks every early
   return away and requires each route to answer 403 and forward nothing.

## What it costs

- **No more "dashboard on the LAN".** An operator who wants to watch the fleet from
  another machine must tunnel (`ssh -L 3000:127.0.0.1:3000`), which keeps the
  connection loopback at the dashboard's end. Remote mode is for pages only.
- **`next start` and `next dev` alone no longer work for the API.** They answer 403
  naming `server.mjs`, and no environment variable changes that. Deliberate: they
  bind every interface and never see the socket.
- **`DASHBOARD_ALLOW_REMOTE=1` changed meaning.** It used to turn the gate off. It now
  turns credentials off. Anyone who relied on the old meaning was exposing
  host control to their network, so the change is the fix.
- **One more file to keep honest.** `server.mjs` and the middleware share
  `src/lib/dashboard-exposure.mjs`, so they cannot disagree about "loopback", and
  `src/dashboard-server.test.ts` drives the launcher over real sockets.
- **A reverse proxy on the same machine is a loopback peer.** Putting one in front
  would make every visitor look local to the socket check, and `server.mjs` would
  stamp their requests. Do not put a same-host proxy in front of the dashboard; if
  one is unavoidable, set `DASHBOARD_ALLOW_REMOTE=1`, which stops the stamping and so
  disables every credentialed route. This is stated (here, the website README and
  QUICKSTART), not enforced.

## What changes in the code

- `packages/website/server.mjs`, and `package.json` `start`/`dev` scripts.
- `packages/website/src/lib/dashboard-exposure.mjs`: the socket proof
  (`installSocketProof`, `stampSocketProof`, `requestExposure`), remote mode, path
  normalisation, peer check.
- `packages/website/src/middleware.ts`: exposure first; `isSameOriginLoopbackRequest`
  is the CSRF layer; `playgroundFallbackPermitted` is both.
- `packages/website/src/app/api/chat/completions/route.ts`: the fallback asks
  `socketProofHolds`, not the headers.
- `packages/website/src/lib/socket-proof-gate.ts` (item 6), called by every
  credentialed route, by the middleware, and by every getter in
  `packages/website/src/lib/credentials.server.ts`, the only reader of secrets.
- Tests: `src/dashboard-server.test.ts` (default bind, LAN peer with forged headers
  over a real socket, proof stamping and stripping), `src/dashboard-processes.test.ts`
  (a real `next build`, then real `next start` and `server.mjs` processes against a
  recording upstream), `src/middleware.test.ts`, the chat route's tests.
- `docs/QUICKSTART.md`, `packages/website/README.md`, `scripts/setup_coordinator.py`.

## Amendment, 2026-11-24: the bind record was an input anyone could write

The first version of item 2 had `server.mjs` record its bind in `PI_DASHBOARD_BIND`
and the middleware trust that record. The independent verifier ran `next start`
directly with `PI_DASHBOARD_BIND=127.0.0.1` inherited from the shell, reached
`/api/status`, `/api/node/control` and chat from the LAN with a forged `Host`, and
its stand-in Scheduler received the fleet, operator, node and playground tokens. The
claim that "a wrong bind record still meets the socket" was true only under
`server.mjs`; a bare `next start` has no socket check at all.

An environment variable can be inherited, configured or set by anyone who starts the
process, so it cannot attest to anything `server.mjs` did. The replacement is
something only a running `server.mjs` can produce: a per-process random secret that
exists in its memory and nowhere else, stamped per request after the peer check.
Next's middleware is on the Node.js runtime (`config.runtime = "nodejs"`) and runs in
`server.mjs`'s own process, so it reads the same `globalThis` slot; the committed
process test proves that under a real build, and a by-hand run proved it under
`server.mjs --dev`.

## Amendment, 2026-11-25: the structure holds the secrets, not a syntax check

Item 6 was first enforced by an AST ratchet, `route-proof-inventory.test.ts`, that
asked of every `route.ts` whether each handler called the proof helper *before* it
touched a credential. The independent verifier returned FAIL on it with four
lint-clean ways past: a `route.js` was never inventoried; a nested function
declared after the guard but called before it passed the position check;
`export { x } from` re-exports were not followed; and only a literal
`process.env` was recognised, so `globalThis.process.env.X`,
`import { env } from "node:process"` and `const p = process; p.env.X` all read a
secret unseen. Each could be patched, and each patch would invite the next
spelling. The behaviour was right throughout; the ratchet was a model of the
syntax, and syntax has no end.

**So the secrets moved behind a capability.** `src/lib/credentials.server.ts`
holds `SECRET_ENV_NAMES` (fleet, operator, node, playground) and is the only file
that reads them. Its getters (`getFleetToken`, `getOperatorToken`, `getNodeToken`,
`getPlaygroundJwt`, and `schedulerHeaders`, `nodeHeaders`, `nodeAuthHint` built
on them) take the request and check its proof first; `playgroundCredential` asks
them before it consults its cache. There is no call that yields a secret for an
unproved request. The module refuses to load in a browser, and no `"use client"`
module may import it, directly or transitively (we use that check and a runtime
guard rather than the `server-only` package, which is not a dependency here).

**And the ratchet became checks with nothing to model**, in
`src/credential-boundary.test.ts`, over every file under `src/`, `server.mjs`,
and every root-level file of the website matching `next.config.*`, `middleware.*`,
`instrumentation.*`, `postcss.config.*`, `tailwind.config.*` or `*.config.*`, of
any extension. The root files are found by that pattern, not listed (amended
2026-11-26: a fixed list missed `next.config.js` and `.mjs`, which Next prefers
over `.ts`). Those config files also may not set `env:` or `publicRuntimeConfig`
with a secret-looking name, a spread, a computed key or a non-literal value,
because Next inlines both into the client bundle:

- **(a) Secret names.** No file but the credential module contains the name of
  a secret variable, or a string literal that is a `_`-aligned fragment of one.
  Reading one variable by name needs that name written somewhere, so this covers
  every spelling of `process`, any helper shape and any file extension at once.
  It does not prevent reading the environment without a name: that is what (b)
  (the environment as a whole) and (f) (`.env` files, `@next/env`, child
  processes) are for.
- **(b) Raw environment access.** Outside the credential module, `server.mjs` and
  `src/lib/dashboard-exposure.mjs` (non-secret config readers that take
  `process.env` whole as a default parameter), `process` may appear only as
  `process.env.NAME` or `process.env["NAME"]`, directly or via `globalThis`. A
  computed key, `Object.keys(process.env)`, a spread, an alias, `node:process`
  and `globalThis["process"]` all fail.
- **(e) Secret-looking names** (added 2026-11-26, after the verifier's second
  FAIL: `process.env.SCHEDULER_ADMIN_TOKEN` passed (a), which knows only the
  listed names). No code file anywhere in `packages/website` outside the
  credential module, `node_modules` and `.next` reads an env var whose name
  matches `/(TOKEN|SECRET|KEY|JWT|PASSWORD|CREDENTIAL|PRIVATE)/i` unless the
  explicit `NON_SECRET_ENV_NAMES` allowlist names it. Every secret-looking
  variable the credential module reads must be in `SECRET_ENV_NAMES`, and its
  only computed read is `process.env[SECRET_ENV_NAMES[...]]`, so the list cannot
  drift from what is read.

- **(f) Indirect reads** (added 2026-11-26, tightened 2026-12-04). Outside the
  credential module, and including the allowlisted raw-environment readers: no
  `fs` operation -- read, copy, rename, link, symlink, open, stream -- whose
  arguments hold a path literal containing `.env` in any case; no call of any kind
  with a string argument naming a `.env` file path (`run("cat .env.local")`); no
  import or `require` of `@next/env` (or `dotenv`) and no `loadEnvConfig` call;
  and **no `child_process` at all**: any string literal naming the module fails,
  however it is then loaded (an unbound `require("node:child_process").execSync`
  binds no name, which is how the per-call env check was bypassed), as does any
  *mention* of `getBuiltinModule` or `createRequire` -- an identifier (import
  specifier, alias source, destructured key, property access, a value taken
  without calling it) or a string literal (`process["getBuiltinModule"]`), not
  only a call. No shipped website file needs a child process, `server.mjs`
  included, so nothing is allowlisted.
- **(f), module bans** (added 2026-12-05). In **every** shipped file, the
  credential module included: no import, re-export, `require` or `import()` of
  `module`/`node:module` (it exports `createRequire`, so
  `import { createRequire as cr }` failed nothing before) or of
  `fs`/`node:fs`/`fs/promises`/`node:fs/promises`. The fs ban is structural: a
  `.env` path held in a variable (`const P = ".env.local"; readFileSync(P)`) is
  invisible to the literal checks above, so the module itself is the boundary.
  The allowlist (`FS_ALLOWLIST`) is empty, because no shipped file reads a file.
  Also in every shipped file (added 2026-12-05): no use of the free identifier
  `require` other than as the callee of a direct call. A module is visible only in
  `require("x")`, so binding the loader to another name (`const r = require;
  r("node:fs")`), passing it (`f(require)`), `{ require }`, `(0, require)(x)`,
  `require.main.require(x)`, `require.call(...)` and `const { require: r } = module`
  all fail. A property name (`x.require`, `{ require: 1 }`) is not the loader and
  passes.
- **Non-code root configs** (a `next.config.json`, a `*.config.yaml`) fail on a
  secret-looking token in any case (`apiToken`), not only UPPER_SNAKE. Next loads
  none of these formats; the check fails closed on a file nobody should add.

Test files are exempt from all of them, because they set these variables up; in
exchange no shipped file may import a test file or `import()` a computed
specifier. Each of the verifier's bypasses, and a `route.js` that reads a secret,
is planted in a copy of the real source by the same test file, which asserts the
checks go red on every one.

**What is prevented, then.** A file other than the credential module cannot read
a listed secret by writing its name (a), cannot read an unlisted secret-looking
variable by writing its name (e), cannot take the environment whole (b), and
cannot reach it through a `.env` file, `@next/env` or a child process by any of
the spellings in (f).

**Accepted residuals, under D14's scope**, listed explicitly. None is caught by
(a)–(f):

- a variable name assembled from fragments split inside a segment
  (`"TOK" + "EN"`), or re-cased at run time;
- a name assembled from character codes (`String.fromCharCode(...)`);
- a loader none of (d)/(f) names: (d) fails a computed `import()` or `require()`,
  and (f) fails any mention of `createRequire`/`getBuiltinModule` and any import
  of `module`, and (f) fails `require` used other than as a direct call, but the
  CommonJS free variable `module` (`module.require(x)`), `eval`, `new Function`,
  `process.binding("fs")`,
  and a property key built at run time (`process["getBuilt" + "inModule"]`) are
  not modelled. Each is the only remaining way to reach `fs` or `child_process`;
- so a `.env` file can still be read, but only through one of those loaders: the
  path checks no longer matter for code that imports `fs`, because none may.

These checks guard against honest mistakes and lazy code, not a
hostile author, who could equally edit the test. The backstops are the behaviour
tests, which call every route without a proof and see nothing forwarded, the
independent verifier, and review of the diff.
