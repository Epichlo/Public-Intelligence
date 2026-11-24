# Quickstart: one coordinator, one host, one developer

This is the Definition of Done walkthrough from [`ROADMAP.md`](../ROADMAP.md) as a
set of commands. Three people take part, and they can be the same person:

- the **operator** runs the Scheduler (the coordinator);
- the **host** runs a node on a machine with Ollama;
- the **developer** calls the OpenAI-compatible API.

**What has been run and what has not.** Everything below was run on one machine over
loopback by `scripts/verify_walkthrough.py`, with a stand-in Ollama and with a real
one. A host on a second machine, across a NAT, with TLS in front of the Scheduler,
has **not** been run from this checkout: that is ROADMAP 1.5 and it is UNVERIFIED.
`install.ps1` is UNVERIFIED too. Read [`OPERATING.md`](OPERATING.md) before running
this for anyone but yourself.

## 1. Operator: set up and start the coordinator

```bash
git clone https://github.com/Epichlo/Public-Intelligence.git && cd Public-Intelligence
python3 -m venv .venv
.venv/bin/python -m pip install -e packages/shared -e packages/scheduler
.venv/bin/python scripts/setup_coordinator.py
cd packages/scheduler && ../../.venv/bin/python -m scheduler.main
```

`setup_coordinator.py` writes `packages/scheduler/.env` (mode 600) with a fleet
token, an operator token, the signing keypair's paths and the database path. It
prints no secret and never overwrites that file.

It also writes `packages/website/.env.local` (mode 600) with the Scheduler's address
and the same two tokens, so the dashboard's Scheduler pages work on the operator's
machine without copying anything by hand. If that file is already there it keeps
every line and gains only what it lacks. The playground needs no token of its own
on this machine: the dashboard's server asks the Scheduler for a one-hour
`playground` credential with the operator token, keeps it in memory and renews it,
and uses it only for visitors on localhost
([D17](decisions/D17-the-playgrounds-credential.md)). One thing it does not do: if
you later run `./install.sh` on this same
machine to host a node, the installer leaves an existing `.env.local` alone, so add
`NODE_URL` and `NODE_AUTH_TOKEN` yourself (the token is `NODE_NETWORK_AUTH_TOKEN` in
`packages/node/.env`). `./install.sh --force` rewrites the file and drops the
Scheduler lines. The dashboard in a browser is UNVERIFIED.

The Scheduler listens on `0.0.0.0:8000` for HTTP and `0.0.0.0:7447` for the Zenoh
mesh that nodes dial. Check it:

```bash
curl http://localhost:8000/health
```

**Off your own network, put TLS in front of port 8000.** A node refuses a plain
`http://` Scheduler URL unless the host is local or private
([D12](decisions/D12-https-off-the-local-network.md)). Port 7447 carries
authenticated but unencrypted traffic; see "Things that are true about the network
path" in `OPERATING.md`.

## 2. Host: install and start a node

On the host's machine, with [Ollama](https://ollama.com) running and at least one
model pulled (`ollama pull llama3.2:1b`). The operator gives the host the fleet
token: the `SCHEDULER_NETWORK_AUTH_TOKEN` line of `packages/scheduler/.env`. Never
the operator token.

```bash
git clone https://github.com/Epichlo/Public-Intelligence.git && cd Public-Intelligence
read -rs -p 'Fleet token: ' NETWORK_AUTH_TOKEN; echo; export NETWORK_AUTH_TOKEN
./install.sh --scheduler-url https://scheduler.example \
  --bootstrap-router tcp/scheduler.example:7447 --start
```

On the coordinator's own machine, `--scheduler-url http://localhost:8000
--bootstrap-router tcp/127.0.0.1:7447`. If the operator has issued invite codes
(`scripts/mint_invite.py --issue`), also `export INVITE_CODE=...` first.

The installer measures the machine, generates the node's own credential, writes
`packages/node/.env`, and `--start` leaves the node running. By design the node
dials out and is served over that session, so nothing should need to be forwarded to
it. That has not been tested across a real home NAT (ROADMAP 1.5): it has been run on
one machine, and once between two machines on the same network.

Check that it registered, not only that it is running:

```bash
curl -s http://localhost:8080/health/ready
```

`"scheduler_registered": true` and `"wan_connected": true` mean the Scheduler knows
the node and the mesh session is up. If it is not registered, `registration_error`
says what kind of failure it was and `registration_hint` says what to change:
`Scheduler HTTP 401` is a wrong fleet token, `Scheduler HTTP 403` a missing invite
code, `Scheduler unreachable` a wrong URL or a Scheduler that is down. The node keeps
retrying, so fixing the cause is enough. `./scripts/launch_host_node.sh logs` has the
detail.

The operator can see the node, with the hardware it measured and the models Ollama
has, using both tokens from `packages/scheduler/.env`:

```bash
curl -s http://localhost:8000/nodes \
  -H "X-Network-Auth-Token: $FLEET" -H "X-Operator-Token: $OPERATOR"
```

## 3. Developer: get a credential and call the API

The operator issues a credential and hands it over. Either on the coordinator:

```bash
.venv/bin/python scripts/mint_token.py --tenant alice --hours 24
```

or over HTTP, with both tokens:

```bash
curl -s -X POST http://localhost:8000/v1/credentials \
  -H "X-Network-Auth-Token: $FLEET" -H "X-Operator-Token: $OPERATOR" \
  -H "Content-Type: application/json" -d '{"tenant_id": "alice", "ttl_hours": 24}'
```

The developer uses it as an OpenAI API key:

```python
from openai import OpenAI

client = OpenAI(base_url="https://scheduler.example/v1", api_key="<the token>")
print([m.id for m in client.models.list()])
stream = client.chat.completions.create(
    model="llama3.2:1b",
    messages=[{"role": "user", "content": "Say hello in five words."}],
    stream=True,
)
for chunk in stream:
    print(chunk.choices[0].delta.content or "", end="")
```

`tests/test_openai_sdk.py` runs these calls in the gate with `openai` 3.50.0 against
a real Scheduler process and a real node, on one machine with a stand-in for Ollama:
`models.list()`, a streamed and a non-streamed completion, and the refusals. With a
real Ollama they were run by hand once, on 2026-11-13, and no test repeats that.

A model no registered node lists answers 404 `model_not_found`, which the SDK raises
as `NotFoundError` and does not retry. A model that is listed but cannot be served
right now, and a coordinator with no nodes at all, answer 503
([D16](decisions/D16-unknown-model-is-404.md)). A stream that fails after it has
started ends with an `error` event, which the SDK raises as `APIError`.

There is no revocation. A token is valid until it expires, so issue short ones.

## 4. Host: see the request and the credits

```bash
cd packages/website && npm ci && npm run build && npm start
```

Open <http://localhost:3000/dashboard> on the host's machine. The installer already
wrote `packages/website/.env.local` with the node's control token. The
"Contributed" panel shows credits, request totals and the recent requests this
machine served. It reads them from the host's own node, which asks the Scheduler
with the node's own credential ([D15](decisions/D15-a-host-reads-its-own-contribution.md));
no operator secret is on the host.

Without the website:

```bash
curl -s http://localhost:8080/api/v1/node/contribution \
  -H "X-Network-Auth-Token: <NODE_NETWORK_AUTH_TOKEN from packages/node/.env>"
```

Credits are an accounting unit. They are **not redeemable**
([D2](decisions/D2-economics.md)).

`npm start` runs `server.mjs`, which binds **127.0.0.1**, so the dashboard is not
reachable from the network. Its API serves credentials only on a loopback bind; bound
anywhere else, or with `DASHBOARD_ALLOW_REMOTE` set, those routes are disabled, not
opened ([D18](decisions/D18-the-dashboard-trusts-its-socket-not-its-headers.md)). To
watch from another machine, tunnel: `ssh -L 3000:127.0.0.1:3000 <host>`. Do not run
`next start` directly; it binds every interface and the API refuses it.

**Do not put a same-host reverse proxy in front of the dashboard.** A proxy on the
same machine connects from 127.0.0.1, so the dashboard's socket check sees every
visitor as local and would hand them host and operator credentials. Tunnel instead.
If a proxy is unavoidable, start the dashboard with `DASHBOARD_ALLOW_REMOTE=1` and
keep it set, which disables every credentialed route behind it.

The dashboard's browser pages were not driven by any test here; the route it calls and
the parsing behind the panel were.

## 5. Operator: restart the coordinator

Stop the Scheduler and start it again with the same command. Nodes, their
credentials, credit balances and usage history come back from
`packages/scheduler/scheduler-state.db`. Heartbeats and mesh reachability are
observations and are not restored: each node shows as reachable again once its next
heartbeat arrives, a few seconds later. Issued credentials keep working, because the
signing key did not change.

Back that file up yourself. Nothing else does.

## Check all of it on one machine

```bash
.venv/bin/python scripts/verify_walkthrough.py
.venv/bin/python scripts/verify_walkthrough.py \
  --ollama-url http://localhost:11434 --model llama3.2:1b
```

The first uses a stand-in model daemon and needs nothing installed. The second uses
your Ollama. Both start a real Scheduler and a real node on free loopback ports,
walk steps 2 to 5 above and the restart, and print PASS or FAIL for each.
