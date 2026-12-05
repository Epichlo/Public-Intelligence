# Operating a node or a coordinator

What you take on by running this. Read it before running this for anyone but
yourself.

**This is not legal advice.** See [D3](decisions/D3-terms-and-liability.md) — the
legal half of that question has not been reviewed by counsel, and the engineering
response was to narrow the product until the exposure is small and clearly assigned.
The narrowing does not eliminate the risks below; it makes them yours to accept
knowingly.

## If you run a **host node**

Your machine executes prompts and returns generated text.

**You are the egress point.** Whatever your node generates leaves your network from
your IP address. The system does no content filtering anywhere — not on input, not on
output, not at the coordinator. If a requester prompts your node into producing
something illegal where you live, your machine produced it and your connection carried
it.

**Residential ISP terms commonly prohibit commercial serving.** Most consumer
broadband contracts forbid running servers or reselling capacity. Under
[D2](decisions/D2-economics.md) there is no payout, which helps, but "not a commercial
service" is a judgement your ISP makes, not you.

**Your node dials out; nothing dials in.** Inference arrives over the Zenoh session
your node opened (ROADMAP 1.1), so no port forwarding is required and no inbound
firewall hole is opened. This is a real safety property and it is why the design is
shaped this way. It has been run on one machine and between two machines on one
network; it has not been tested across a real home NAT (ROADMAP 1.5).

**Your node's control API fails closed.** `NODE_NETWORK_AUTH_TOKEN` is generated per
install and required by `/infer`. A node without it serves nothing rather than serving
everyone. Do not blank it to "make it work".

**Anything you can see, you can see.** Prompts routed to your node are readable by you
in full. That is inherent to running inference, and it is why the coordinator sends
you nothing it does not have to.

**Your node keeps recent completions in memory, not on disk.** The artifact store
that saved each task's output under your temp directory was deleted on 2026-08-23.
What remains is an in-memory memo of `/infer` answers, lost on restart, bounded by
`NODE_COMPLETION_CACHE_TTL_SECONDS` (default 600; `0` turns it off) and
`NODE_COMPLETION_CACHE_MAX_BYTES` (default 32 MiB).

**Your node id must be a plain name.** It is spliced into Zenoh key expressions,
where `*`, `**` and `/` are wildcards and separators, so the Scheduler accepts only
`NODE_ID_PATTERN` in `pi_shared.mesh_protocol`: 1 to 128 characters, starting
with a letter or digit, then letters, digits, `.`, `_` or `-`. No spaces, no
slashes, no trailing newline.

- **Registration refuses a bad id.** The Scheduler returns a validation error and
  the node never joins the registry. Fix `NODE_ID` in `packages/node/.env`.
- **A stored record with a bad id is dropped on reload.** Nodes registered before
  this rule existed may have one in the Scheduler's SQLite store. On restart
  `SQLiteStore.load_nodes` skips that row and logs
  `persistence_skipped_unreadable_node` at ERROR. The node is not in the registry
  until it re-registers, and it can only do that under a valid id.
- **`install.sh` generates `node-host-<hostname>`.** It keeps only the hostname's
  letters and digits, lowercases them, and cuts them to 118 characters so the id
  fits in 128. Two hosts whose cleaned hostnames share the same first 118
  characters get the same id. Set `NODE_ID` by hand if that applies to you.

**Upgrading the launcher while a node is running.** `scripts/launch_host_node.sh` now
records `packages/node/node.identity` at `start` and trusts the PID only if it still
matches. A node started by an older launcher has `node.pid` but no identity file:

- If its command line is the one the launcher uses, `status` reports it RUNNING
  with a warning that an older launcher started it, and `stop` stops it as usual.
  Run `restart` once to record an identity.
- If not, `start`, `stop` and `status` leave the process **and** `node.pid`
  alone and print the PID and its command line. Stop that process yourself if it
  is your node, delete `node.pid`, then run `start`.

## If you run the **coordinator** (Scheduler)

**You are a trusted party, and a single point of failure.** All matchmaking, the
registry, the ledger and every credential live in one process (see
[D5](decisions/D5-decentralisation-claim.md)). If it is down, nothing dispatches. If it
is compromised, every node credential in it is compromised.

**Prompts pass through you.** The Scheduler proxies request bodies to nodes. It does
**not** store them: metering records token counts, model, tenant and serving node, and
`UsageRecord` has no field that can hold prompt or completion text — enforced by
`tests/test_metering_privacy.py`, not by intention. That is the single design decision
keeping your data-protection exposure small. **If you add logging that captures request
bodies, you have undone it.**

**You decide who joins.** Registration requires `SCHEDULER_NETWORK_AUTH_TOKEN` *and*,
once you have issued any, an invite code ([D4](decisions/D4-sybil-resistance.md)):

```bash
scripts/mint_invite.py --issue --label "alice's workstation"
scripts/mint_invite.py --list
scripts/mint_invite.py --revoke <code>
```

The code is shown once; only its SHA-256 is stored. Codes are single-use unless you
pass `--max-uses`, and **revoking one does not evict nodes already admitted under it**
— that is `DELETE /nodes/{id}`, deliberately kept separate so revocation is safe
enough to actually reach for. Eviction needs `SCHEDULER_OPERATOR_TOKEN` set on the
Scheduler and sent as `X-Operator-Token`; keep it off every node, or any node can
evict any other ([D10](decisions/D10-eviction-needs-identity.md)).

**Until you issue your first code, registration is open to anyone holding the fleet
token**, and the Scheduler logs `invite_admission_disabled` at startup saying so. That
fallback exists so upgrading does not lock you out of your own fleet. Once you issue
one, you are in invite mode permanently — including after every code is spent, which
is deliberate: an admission check that switched itself off once its last code was used
would be worse than none.

**Setting one up.** `scripts/setup_coordinator.py` generates the fleet token, the
operator token and the signing keypair, writes them to `packages/scheduler/.env`
(mode 600) and prints how to start the Scheduler, add a host and issue a credential.
It never overwrites that file. [`QUICKSTART.md`](QUICKSTART.md) walks the whole path.

**You decide who calls.** The gateway requires an RS256 JWT, and with no
`SCHEDULER_JWT_PUBLIC_KEY` (the PEM itself) or `SCHEDULER_JWT_PUBLIC_KEY_PATH` (a file
holding it) configured it refuses **everyone** rather than falling back
to a default — deliberately (ROADMAP C4). Set one form, not both. A path that cannot
be read stops the Scheduler at startup and names the file. `POST /v1/credentials` issues requester
tokens. It needs `SCHEDULER_OPERATOR_TOKEN` set and sent as `X-Operator-Token`, on top of
the fleet token: every admitted node holds the fleet token, so on its own it would let
any node mint credentials for any tenant ([D10](decisions/D10-eviction-needs-identity.md)).
Unset, issuance is off.

**You decide who reads the dashboard.** `/status`, `GET /nodes`, `GET /nodes/{id}`,
`/nodes/telemetry`, `/nodes/{id}/telemetry`, `/usage`, `/nodes/{id}/usage`,
`/nodes/canary` and `/metrics` need
`X-Operator-Token` on top of the fleet token, for the same reason
([D11](decisions/D11-dashboard-reads-need-the-operator.md)). Unset, nobody reads them.
The website's server-side proxy sends it from **`SCHEDULER_OPERATOR_TOKEN`** in the
website's own environment, next to `SCHEDULER_URL` and `SCHEDULER_NETWORK_AUTH_TOKEN`.
Set it there as a plain server env var — never as `NEXT_PUBLIC_*`, which Next.js inlines
into the browser bundle. `scripts/watch_scheduler.py` polls `/metrics` and reads the
operator token from `SCHEDULER_OPERATOR_TOKEN` in its environment (`--operator-token`
overrides it, but a flag's value shows in a process listing); without it every poll
reports `unauthorised`.

**A remote Scheduler needs HTTPS.** A node refuses to start with a plain `http://`
`NODE_SCHEDULER_URL` (`--scheduler-url`) unless the host is `localhost`, a loopback,
RFC1918, ULA or link-local address, a single-label name such as a compose service, or
a `.local` name: the node sends its credential and the fleet token on every request
([D12](decisions/D12-https-off-the-local-network.md)). There is no opt-out flag; put
TLS in front of the Scheduler (a reverse proxy is enough).

A gateway token must carry `iss: public-intelligence-scheduler` and
`aud: public-intelligence-gateway`, which `/v1/credentials` and `scripts/mint_token.py`
set; a token signed with the same key for anything else is refused. Tokens minted
before 2026-11-03 carry neither and must be re-issued.

**There is no revocation.** JWTs are stateless: the gateway checks a signature and asks
nothing else, so an issued token is valid until it expires. Issue short ones —
`SCHEDULER_CREDENTIAL_MAX_TTL_HOURS` caps this server-side, default 30 days — and
rotate the signing key if you need to invalidate everything at once.

**Rotating the signing key.** Rotation is a sequence, not an outage. The secondary
slot holds the **incoming** key; the primary keeps the outgoing one until it retires.
The Scheduler accepts a token signed by either. The `kid` header only says which key
to try first, so a token keeps verifying when its key changes slot.

1. `scripts/mint_token.py --generate-keypair --kid secondary` writes the new pair to
   `.secrets/jwt_*_key_secondary.pem` beside the old one, without touching it.
2. Set `SCHEDULER_JWT_PUBLIC_KEY_SECONDARY` to the new public key and restart the
   Scheduler. Leave `SCHEDULER_JWT_PUBLIC_KEY` as it is. If the Scheduler issues tokens
   (`POST /v1/credentials`), set `SCHEDULER_JWT_PRIVATE_KEY_PATH_SECONDARY` to the new
   private key too. Old and new tokens both verify from here on.
3. Sign every new token with the new key: `scripts/mint_token.py --kid secondary`, or
   `"kid": "secondary"` in the `/v1/credentials` body.
4. When the last token signed with the old key has expired (at most
   `SCHEDULER_CREDENTIAL_MAX_TTL_HOURS` after step 3), promote the new key. Move
   `.secrets/jwt_private_key_secondary.pem` over `jwt_private_key.pem` and
   `jwt_public_key_secondary.pem` over `jwt_public_key.pem`. Then set
   `SCHEDULER_JWT_PUBLIC_KEY` (and `SCHEDULER_JWT_PRIVATE_KEY_PATH`) to the new key,
   unset both `_SECONDARY` variables, and restart. Tokens signed with the old key are
   now refused (401). Tokens minted under `kid: secondary` still verify, and new ones
   are minted without `--kid`.

`tests/test_jwt_rotation_walk.py` walks these steps against the real gateway.

**The API schema and docs pages are off.** The Scheduler does not serve FastAPI's
`/openapi.json`, `/docs` or `/redoc` (all 404) unless `SCHEDULER_API_DOCS=true`.
When on, they answer anyone without a credential. The schema names every route and
model but no credential or node data. Turn it on for local development only. While
it is on the Scheduler logs `api_docs_enabled` at WARNING on every startup.

**Health and readiness.** Both probes are public.

- `GET /health` is **liveness**: 200 whenever the process is serving. It checks
  nothing else. Point a liveness probe at it (for example a Kubernetes
  `livenessProbe`). A Docker restart policy does not use it: `restart:` acts only
  when the process exits and ignores `HEALTHCHECK` status.
- `GET /health/ready` is **readiness**: 200 only when the Zenoh mesh router has a
  session **and** the SQLite store answers a one-row read. Otherwise it is 503 with
  `"status": "not_ready"`. The body's `mesh` field (`up`/`down`) and `store` field
  (`ok`/`error`/`disabled`) name the cause. `disabled` means
  `SCHEDULER_DATABASE_PATH=""`; that counts as ready, because you chose it. Nodes
  are not checked, so a Scheduler with no nodes is ready.

  A failed `zenoh.open` (for example, port 7447 already taken) is only logged at
  startup (`zenoh_router_open_failed`). After that, HTTP keeps working and
  `/health` stays 200, but nodes cannot reach the mesh. Readiness is the probe that
  shows it. The Scheduler image's `HEALTHCHECK` and the `docker-compose.test.yml`
  healthcheck that the nodes' `service_healthy` waits on both probe
  `/health/ready`. **Upgrading:** an external monitor that used `/health` to mean
  "mesh is up" never meant that. Switch it to `/health/ready`.

## Upgrading

**Upgrade every node and the Scheduler together when the mesh protocol version
changes.** `PROTOCOL_VERSION` in `pi_shared.mesh_protocol` went from 1 to 2 on
2026-11-11 (the request body digest changed, M-2b51a5239e), and from 2 to 3 on
2026-11-23 (the digest also signs `max_tokens`, so a mesh peer cannot strip or raise
the generation cap), and from 3 to 4 on 2026-12-05 (the digest also signs
`temperature`, which the gateway now forwards to Ollama, M-cfea309e1b). Peers on
different versions cannot serve each other over the mesh. What you see when versions
are mixed (shown for 1 and 2; 3 and 4 behave the same way):

- **v2 Scheduler, v1 node** (or the reverse): the node logs `Rejected mesh inference
  query: Unsupported mesh protocol version: 2.` (or `1`) and answers with an unsigned
  error. The Scheduler cannot trust an unsigned reply's text, so it logs
  `mesh_reply_rejected` with `Mesh reply is unsigned: ... Likely a mesh protocol
  version mismatch ...`, and the request fails with **502**.
- **There is no HTTP fallback.** A reply that arrived is never treated as silence
  (decision [D13](decisions/D13-signed-mesh-replies.md)): otherwise any mesh peer
  could force a downgrade by answering unsigned. Every request routed to a
  mismatched node fails until both sides run the same version.
- Registration, heartbeats and telemetry are unaffected, so the node still shows as
  online. The 502s on inference are the symptom.

The same unsigned-reply message also appears when the node's token is not the one
the Scheduler holds for it; the node's own log line says which.

**There is no default bootstrap router any more** (2026-11-11, M-938792fed4). The
Scheduler used to dial `tcp/bootstrap.public-intelligence.net:7447` whenever
`SCHEDULER_BOOTSTRAP_ROUTERS` was unset. Nobody registers or operates that domain
([D6](decisions/D6-is-there-a-network.md)), so whoever registered it would have received
a connection from every Scheduler. The default is now empty, like the node's. A
Scheduler with neither `SCHEDULER_BOOTSTRAP_ROUTERS` nor `SCHEDULER_ZENOH_PEER_ENDPOINTS`
set dials nothing. It still listens on `SCHEDULER_ZENOH_LISTEN_ENDPOINTS` (default
`tcp/0.0.0.0:7447`), and nodes dial in to it, so a single Scheduler loses nothing. If
you peer Schedulers over WAN and relied on the old default, list your own router in
`SCHEDULER_BOOTSTRAP_ROUTERS` (a JSON list, e.g. `["tcp/router.example.org:7447"]`).

**An unloadable signing key is now a 503, not a 500** (2026-11-11, M-e178e1afbd).
Some keys could not be loaded by `POST /v1/credentials`: an encrypted
(passphrase-protected) PEM at `SCHEDULER_JWT_PRIVATE_KEY_PATH`, a key type the
cryptography backend does not support, a malformed file or an unreadable path. Any of
these used to escape as a bare 500 with a traceback. Now the request gets **503**
`Signing key for kid '<kid>' could not be loaded.` The Scheduler logs
`credential_signing_key_unreadable` with `kid`, `path` and the error. The key material
is never logged. To fix it, look at the file that log line names:
- if it is encrypted, write an unencrypted copy readable only by the Scheduler's user
  (`openssl pkey -in key.pem -out key-plain.pem`, then `chmod 600`), and point the
  variable at it. The Scheduler loads keys with no passphrase, and none can be
  configured;
- if it is not an RSA key, generate one with `scripts/mint_token.py --generate-keypair`;
- if the path is wrong or unreadable, fix the path or its permissions.

Issuance only reads the key when a request arrives, so the first sign of a bad key
is that 503, not a startup error.

**Changes on 2026-11-26:**

- **The Scheduler's `POST /infer` is gone (D20).** It served any fleet-token holder,
  which is every node, with no tenant or metering. It now takes the requester JWT and
  answers 410 Gone with a pointer to `/v1/chat/completions`; the fleet token alone is
  401. The website's inference probe uses `/v1/chat/completions` and needs
  `SCHEDULER_PLAYGROUND_JWT` (a token from `POST /v1/credentials`). The node's own
  `/infer` is unchanged.

**Changes on 2026-11-12:**

- **`POST /infer` answers 422 to `"stream": true`.** It returns one JSON object and
  never a stream. It used to accept the flag and ignore it. For a stream, use
  `/v1/chat/completions` with `"stream": true`. Both website trees send
  `stream: false`. Omitting the field is fine.
- **`scripts/mint_invite.py` refuses a database a Scheduler did not make.** The file
  at `SCHEDULER_DATABASE_PATH` must exist and hold the `schema_meta.schema_version`
  row the Scheduler writes on its first start. If the file is missing, the script
  exits 1 with `No Scheduler database at <path>`. If it is not SQLite, or has no such
  row, the script exits 1 with `<path> is not a Scheduler database`. It used to create
  a missing file or write into any SQLite file. A code it printed then had been stored
  somewhere no Scheduler reads. Run the script with the same `SCHEDULER_DATABASE_PATH`
  as the Scheduler, and the same working directory if that path is relative, after
  the Scheduler has started once. It names the file it used on stderr.
- **Installer re-runs keep the settings you did not ask to change.** Without
  `--force` (`-Force`), `install.sh` and `install.ps1` keep an existing
  `packages/node/.env`. They keep its `NODE_SCHEDULER_URL` unless you pass
  `--scheduler-url` (or set `SCHEDULER_URL`), and they keep its own
  `NODE_NETWORK_AUTH_TOKEN`. They change only what you pass. A re-run without
  `--scheduler-url` used to point a remote node back at `http://localhost:8000`.
  `install.sh` also writes `--invite-code` and `--bootstrap-router` on a re-run, where
  it used to drop them. If its re-run adds a missing node credential, the dashboard's
  existing `.env.local` gets the same `NODE_AUTH_TOKEN`. Its `--dry-run` on an
  existing install lists only these changes. `--force` still rewrites the file from
  scratch. The `install.sh` behaviour is tested by running it; the `install.ps1` half
  is checked only by reading the script, because there is no PowerShell here.
- **A node under mesh load can refuse requests with 503.** A node keeps every
  request nonce from the last 30 s (`MAX_CLOCK_SKEW_SECONDS`), up to 4,096
  (`NONCE_CACHE_SIZE`), which is about 68 requests a second. Past that it no longer
  forgets a nonce still inside its window, because doing so made a captured request
  replayable. It refuses the new request instead. The node logs `Rejected mesh
  inference query: Too many mesh requests inside the replay window ...` and sends an
  unsigned 503. The Scheduler cannot trust an unsigned reply, so the caller gets
  **502** (`mesh_reply_rejected`). It clears as the window moves on, so retry. If
  you see it routinely, spread the load over more nodes.
- **Node and Scheduler pin `public-intelligence-shared==1.0.0`.** Both packages
  require exactly the `pi_shared` version in `packages/shared/` from the same
  checkout, because the two sides disagreeing about the mesh protocol fails silently.
  Install it first, as the README and the installers do:
  `pip install -e packages/shared -e packages/node` (or `packages/scheduler`). Any
  other version makes `pip install` fail with `No matching distribution found for
  public-intelligence-shared`. Do not upgrade it on its own. A release that changes
  `pi_shared` bumps its version and both pins together.

**Changes on 2026-11-15:**

- **A model no node lists is a 404, not a 503**
  ([D16](decisions/D16-unknown-model-is-404.md)). `POST /v1/chat/completions` answers
  404 with `error.code: "model_not_found"` when nodes are registered and none
  advertises the model. A model that is advertised but cannot be served now, and an
  empty fleet, still answer 503. A client that matched 503 to detect a wrong model
  name must match 404.
- **A stream that fails part-way ends with an `error` event.** It used to end with a
  content chunk reading `[Error: ...]` and `finish_reason: "error"`. It is now
  `data: {"error": {"message", "type", "code", "param"}}`, as OpenAI sends, still with
  no `[DONE]`. A client that searched the text for `[Error:` will not find it.
- **Token counts recorded before 2026-11-13 are overstated for streamed mesh
  requests, and are not corrected.** A Scheduler older than `dbce566` metered a
  completion streamed over the mesh by the length of Ollama's JSON frames, so its
  `completion_tokens` is several times too high. New records are right. The old
  rows in `usage_records` are left as recorded: the table has no column saying
  whether a request was streamed or which transport carried it, so the affected
  rows cannot be told from the rest, and a rewrite would be a guess. **Credits and
  balances are unaffected**: a credit is machine-time and never used the token
  count. Every figure the API and the dashboard show covers the most recent 500
  requests, so the overstated rows leave those figures as new requests arrive.
  Each database records when a Scheduler that counts exactly first opened it
  (`schema_meta.token_counts_exact_from`). `/usage`, `/nodes/{id}/usage`,
  `/nodes/{id}/contribution` and `/metrics` report that time and
  `requests_before_exact_token_counts`, the number of requests in their window
  recorded before it, and the host's panel shows a note while that number is above
  zero. It counts requests that *may* be affected, not ones known to be: a
  database upgraded between 2026-11-13 and this marker's introduction is marked
  later than the fix, so the note errs towards warning.

## Things that are true about the network path

**Zenoh links are plaintext by default.** Messages that change registry state —
telemetry, heartbeats — are AES-256-GCM enveloped under each node's own token (ROADMAP
2.7). Mesh *inference* is authenticated by HMAC proof-of-possession, which proves who
sent it and that it was not tampered with. **It does not make the prompt confidential
in transit.** If your nodes are not on a network you trust, terminate Zenoh over TLS or
tunnel it. This is not a default and you have to do it.

**`region` is self-asserted.** A node reports its own region and the Scheduler believes
it. It is a matchmaking hint. **It is not a data-residency control**, and must not be
presented to anyone as one.

**CORS is off unless you turn it on.** With no origins configured the middleware is not
installed (ROADMAP 2.3). Adding `*` to the allowlist is a startup error on purpose:
with credentials enabled, Starlette reflects the caller's own origin rather than
sending a wildcard, so `*` is not "permissive", it is "every origin, with credentials".

## Running the gate (`./scripts/verify.sh`) needs a package index

The full gate ends by running `install.sh` for real against a throwaway copy of the
tree, and `install.sh` pip-installs. Without a reachable package index that step
FAILS, and so does the gate: there is no "offline, skipped" outcome, because every
attempt to tell an outage from a broken install also, somewhere, reported a broken
install as skipped. When it fails, the gate says whether pip looked unable to reach
an index and shows the end of pip's output. Run it online, or set `PIP_INDEX_URL`
(and `PIP_EXTRA_INDEX_URL`, if you use one) to a mirror the machine can reach.

## What this software does not have

Stated so you do not discover it by needing it:

- **No content filtering, moderation, or abuse pipeline.** None. Anywhere.
- **No rate limiting worth the name.** In-memory, per-instance, resets on restart
  (ROADMAP C5). It absorbs an accident; it does not stop an attacker.
- **No audit log of who read what.**
- **No backups.** Persistence is SQLite at `SCHEDULER_DATABASE_PATH` (default
  `scheduler-state.db`, relative to the working directory, so `/home/scheduler` in
  the image; on by default since ROADMAP C3). On an ephemeral filesystem it
  survives a process restart and is wiped by every redeploy — durability that looks
  like it works. Put it on real disk and back it up yourself.
- **No high availability.** One process.
- **No proof that a node ran the model it *claims*.** Canary verification
  ([D1](decisions/D1-execution-integrity.md)) is implemented and catches a node that
  is not running a model at all — a fixed string, an echo, an empty completion — and
  quarantines it from dispatch after three consecutive failures, visible at
  `GET /nodes/canary`. **It cannot tell a 1B model from the 70B one a node
  advertised**, because both answer the canaries correctly. That gap is real and is
  recorded as `docs/PREMISES.md` P4, not solved.
- **No support.** See [`../SECURITY.md`](../SECURITY.md) for the one channel that
  exists, and its honest response times.

## An acceptable-use policy, if you need one

[`ACCEPTABLE_USE.md`](ACCEPTABLE_USE.md) is a template you can adopt. **The software
enforces none of it.** A policy the code does not implement is a document, not a
control.
