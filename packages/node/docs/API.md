# Public Intelligence Node API

## Overview

The Public Intelligence Node exposes a local HTTP API for inference while communicating with the Scheduler through its REST API.

The Node has two forms of communication:

1. Incoming requests from Clients.
2. Outgoing requests to the Scheduler.

The Node never performs scheduling.

The Scheduler never performs inference.

---

# Local Node API

The following endpoints are exposed by every Node.

---

## POST /infer

Execute inference using a locally hosted model. Supports both standard JSON responses and chunked Server-Sent Events (SSE) streaming responses.

### Request

```json
{
  "model": "llama3-8b",
  "prompt": "Explain black holes.",
  "stream": false
}
```

- `stream` (optional, default `false`): If set to `true`, the Node returns a chunked `text/event-stream` response.

### Response (Standard)

```json
{
  "model": "llama3-8b",
  "response": "Black holes are..."
}
```

### Response (Streaming, when `stream` is `true`)

Returns a stream of SSE event chunks with `Content-Type: text/event-stream`:

```text
data: {"model": "llama3-8b", "response": "Black", "done": false}

data: {"model": "llama3-8b", "response": " holes", "done": false}

...

data: {"model": "llama3-8b", "response": " are...", "done": true}
```

An unknown model is still a `404` before any byte is sent: the node reads the first chunk before answering (`api/inference.py`). A failure after the stream has started cannot change the status, so it ends with one terminal frame, `data: {"ok": false, "status": 502, "error": "..."}` (500 for an unexpected error), which no Ollama chunk carries.

### Errors

400 Bad Request

Invalid request.

404 Not Found

Requested model is not hosted by this Node.

500 Internal Server Error

Inference execution failed.

---

## GET /health

Returns the current health status of the Node and its connection to the local Ollama server.

### Response (Healthy)

```json
{
  "status": "healthy",
  "ollama": true
}
```

### Response (Degraded - Ollama offline, still HTTP 200)

```json
{
  "status": "degraded",
  "ollama": false
}
```

Purpose:

- Liveness checks
- Monitoring
- Local diagnostics

---

## GET /models

Returns every model currently hosted by the Node.

### Response

```json
[
  {
    "name": "llama3-8b"
  },
  {
    "name": "mistral-7b"
  }
]
```

Purpose:

- Local inspection
- Debugging
- Future tooling

---

# Scheduler Communication

The Node communicates with the Scheduler using the Scheduler's public API.

The Scheduler remains the source of truth for network state.

---

## Registration

During startup the Node performs:

```
POST /nodes/register
```

The request contains:

- Node ID (chosen by the node; the Scheduler refuses an id already registered unless the caller proves that record's credential: 403, or 409 if proven)
- Hostname
- Region
- IP Address (self-reported; the Scheduler checks it is an IP or hostname, not that it belongs to the caller)
- Hardware information
- Hosted models

Registration runs at startup and retries with backoff until it succeeds. A heartbeat answered with 404 (the Scheduler restarted or evicted the node) makes the node register again.

---

## Heartbeats

After successful registration the Node periodically sends:

```
POST /heartbeat
```

Heartbeat data includes:

- Queue length
- CPU utilization
- GPU utilization
- Available VRAM
- Available RAM
- Status
- Timestamp

Heartbeats allow the Scheduler to maintain an accurate view of runtime state.

---

## Graceful Shutdown

When possible the Node should notify the Scheduler before shutting down.

```
DELETE /nodes/{node_id}
```

If graceful shutdown is not possible, the Scheduler will eventually detect the missing heartbeats and consider the Node unavailable.

---

# API Philosophy

The Node API should remain extremely small.

Business logic belongs inside the underlying components.

Endpoints should only:

- Validate requests.
- Delegate work.
- Return responses.

No scheduling logic should exist inside the Node API.

---

# Versioning

Version 1.0 exposes only three local endpoints:

- POST /infer
- GET /health
- GET /models

Future versions may introduce additional endpoints, but Version 1.0 intentionally keeps the API minimal.

---

# Error Handling

The API should use standard HTTP status codes.

| Status | Meaning |
|---------|---------|
| 200 | Success |
| 400 | Invalid request |
| 404 | Resource not found |
| 409 | Conflict |
| 500 | Internal server error |

Responses should be deterministic and human-readable.

---

# Security

Authentication is implemented. `POST /infer`, `GET /models` and every control
route require `X-Network-Auth-Token` equal to `NODE_NETWORK_AUTH_TOKEN`
(`src/node/api/auth.py`, `verify_node_auth`, compared with `hmac.compare_digest`).
A node with no token configured refuses them all with 401. `/health` and
`/health/ready` are public probes. Calls to the Scheduler carry the fleet's
`X-Network-Auth-Token` and the node's own `X-Node-Credential`.

Version 1.0 does not implement:

- Authorization beyond that one token (any holder may call every route)
- TLS: the HTTP API is plaintext, so prompts and responses cross the network in
  the clear. Bind it to a trusted network or put a TLS reverse proxy in front.
- Rate limiting on the node

These capabilities belong to future versions of Public Intelligence.