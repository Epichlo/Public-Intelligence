# Scheduler API

## Health

GET /health

Returns scheduler liveness: HTTP 200 with `{"status": "healthy", "version", "environment"}`
while the process runs. Public, like `/health/ready`.

---

GET /health/ready

Returns scheduler readiness: 200 when the Zenoh mesh router has a session and the
SQLite store answers a read, 503 (`"status": "not_ready"`) otherwise. The `mesh`
(`up`/`down`) and `store` (`ok`/`error`/`disabled`) fields name the cause. See
docs/OPERATING.md "Health and readiness".

---

GET /status

Returns the Scheduler operational state, Zenoh transport state, registered
nodes, and each node's latest heartbeat summary.

Requires `X-Network-Auth-Token` and the operator's `X-Operator-Token` (decision D11).

---

## Nodes

POST /nodes/register

Register a compute node.

Headers:
- `X-Network-Auth-Token`: the fleet's shared **admission** secret. Required; a Scheduler
  with none configured refuses every request with 401. Compared, and retained only as
  the fallback credential described next.
- `X-Node-Credential`: **this node's own** secret. Stored, never compared, and used
  afterwards to authenticate to the node's control API and to verify the mesh
  envelopes it seals. Optional: when absent the admission token is stored instead,
  which is what every node did before decision D9 and is why upgrading a Scheduler
  does not strand an already-registered fleet.
- `X-Invite-Code`: required if the Scheduler has issued any (decision D4).

The two are separate headers because one value cannot both equal a secret every host
shares and identify one host. See `docs/decisions/D9-admission-is-not-identity.md`.

Request body: Node

Returns: Node (HTTP 201 Created)

Duplicate node_id returns HTTP 409 Conflict only when the caller presents the
credential already on file (`hmac.compare_digest`); otherwise, including when the
record has no credential, it is 403 and nothing is stored. Recording it before that
check let any fleet-token holder replace another host's credential. A node whose
secret rotated must be removed (`DELETE /nodes/{id}` with `X-Operator-Token`) and
register again.

---

GET /nodes

List all registered nodes.

Requires `X-Network-Auth-Token` and the operator's `X-Operator-Token` (decision D11);
403 without the operator token.

Returns: list[Node] (HTTP 200)

---

GET /nodes/{node_id}

Get a specific node by ID. Same credentials as `GET /nodes`.

Returns: Node (HTTP 200)

Missing node returns HTTP 404.

---

DELETE /nodes/{node_id}

Unregister a node during graceful shutdown.

Headers: `X-Network-Auth-Token`, plus that node's own `X-Node-Credential` or the
operator's `X-Operator-Token` (decision D10); 403 otherwise. Returns HTTP 204; an
unknown node is HTTP 404.

---

## Heartbeat

POST /heartbeat

Update node runtime status and resource utilization metrics.

Headers:
- `X-Network-Auth-Token`: the fleet token (required; 401 if absent or unconfigured)
- `X-Node-Credential`: the reporting node's own credential. A heartbeat for a registered
  node is HTTP 403 unless this header, or failing it `X-Network-Auth-Token`, matches
  the credential on file. A node that registered without `X-Node-Credential` has its
  fleet token on file, so the fleet token alone passes for it (`api/heartbeat.py:35`)

Request body: Heartbeat

Returns: {"status": "ok"} (HTTP 200 OK)

If the node is not registered, returns HTTP 404 Not Found.

---

## Schedule

POST /schedule

Find the best eligible compute node for running a requested model.

Headers:
- `X-Network-Auth-Token`: the fleet token (required; 401 if absent or unconfigured)

Request body: ScheduleRequest (with field model_name: str)

Returns: ScheduleResponse (with fields node_id, hostname, ip_address, region) (HTTP 200 OK)

If no eligible node is found or registered, returns HTTP 404 Not Found.

---

POST /infer

Select an eligible node and forward one non-streaming inference request to its
Node API. Returns the selected `node_id` and the Node's inference result.

Headers: `X-Network-Auth-Token` (required, as for `/schedule`).
Request body: `{"model": str, "prompt": str}` (`stream` may only be `false`).
If no eligible node is found, returns HTTP 404 Not Found.

If the Node is unavailable, returns HTTP 502 Bad Gateway.

---

## Planned APIs

POST /forward

Forward inference request to selected node.
