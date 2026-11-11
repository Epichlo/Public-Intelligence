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
shaped this way.

**Your node's control API fails closed.** `NODE_NETWORK_AUTH_TOKEN` is generated per
install and required by `/infer`. A node without it serves nothing rather than serving
everyone. Do not blank it to "make it work".

**Anything you can see, you can see.** Prompts routed to your node are readable by you
in full. That is inherent to running inference, and it is why the coordinator sends
you nothing it does not have to.

**Your node writes generated completions to disk.** `node/storage/local.py` saves each
task's output under your temp directory, with **no retention policy and no
configuration to turn it off**. That is a known gap, not a feature — if you serve
other people's prompts, their outputs accumulate on your machine until you delete
them.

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

**You decide who calls.** The gateway requires an RS256 JWT, and with no
`SCHEDULER_JWT_PUBLIC_KEY` configured it refuses **everyone** rather than falling back
to a default — deliberately (ROADMAP C4). `POST /v1/credentials` issues requester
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
rotate the signing key if you need to invalidate everything at once. Rotation is a
sequence, not an outage: set the old key as `SCHEDULER_JWT_PUBLIC_KEY_SECONDARY`, sign
new tokens with the new one, and drop the secondary once the last old token has
expired. `scripts/mint_token.py --generate-keypair --kid secondary` writes a second
pair (`.secrets/jwt_*_key_secondary.pem`) beside the first without touching it, and
`--kid secondary` signs with that pair.

## Upgrading

**Upgrade every node and the Scheduler together when the mesh protocol version
changes.** `PROTOCOL_VERSION` in `pi_shared.mesh_protocol` went from 1 to 2 on
2026-11-11 (the request body digest changed, M-2b51a5239e). A v1 peer and a v2 peer
cannot serve each other over the mesh. What you see when versions are mixed:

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

## What this software does not have

Stated so you do not discover it by needing it:

- **No content filtering, moderation, or abuse pipeline.** None. Anywhere.
- **No rate limiting worth the name.** In-memory, per-instance, resets on restart
  (ROADMAP C5). It absorbs an accident; it does not stop an attacker.
- **No audit log of who read what.**
- **No backups.** Persistence is SQLite at `SCHEDULER_DATABASE_PATH` (default
  `scheduler-state.db`, on by default since ROADMAP C3). On an ephemeral filesystem it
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
