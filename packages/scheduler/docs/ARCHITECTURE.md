# Scheduler Architecture

## Purpose

The Scheduler is the control plane of Public Intelligence.

It receives inference requests, determines the most appropriate compute node, forwards the request, and returns the response.

The Scheduler does NOT execute AI models.

The Scheduler does NOT perform distributed inference. It is not implemented anywhere in v1.

Its only responsibility is intelligent request routing.

---

## Responsibilities

- Maintain knowledge of available nodes
- Track node health
- Track node capabilities
- Select the best node
- Forward requests
- Return responses

---

## Current Architecture

Client

↓

Scheduler (FastAPI)

↓

Node Registry

↓

Scheduler Algorithm

↓

Compute Node

↓

LLM

↓

Scheduler

↓

Client

---

## Data Models

### NodeStatus

Enum (StrEnum) representing node operational state: ONLINE, OFFLINE, BUSY, UNKNOWN.

### GPUInfo

Pydantic model for GPU hardware: name, vram_total_gb, vram_available_gb.

### Node

Pydantic model representing static compute node identity and capabilities: identity (node_id, hostname, ip_address, region), hardware (gpu, cpu_cores, ram_total_gb), and available_models.

Defined in src/scheduler/models/node.py. Exported from src/scheduler/models/__init__.py.

### Heartbeat

Pydantic model representing dynamic runtime status and resource utilization of a compute node: node_id, timestamp, status, queue_length, cpu_utilization, ram_available_gb, gpu_utilization, vram_available_gb.

Defined in src/scheduler/models/heartbeat.py. Exported from src/scheduler/models/__init__.py.


---

## Node Registry

### NodeRegistry

Coroutine-safe registry using `asyncio.Lock`, which serialises coroutines on one event loop and does not protect against OS threads. Stores Node objects keyed by node_id in insertion order. Tracks runtime Heartbeat updates and a scheduling dampener for concurrency protection. Provides register, unregister, get, list, update, exists, clear, count, update_heartbeat, get_heartbeat, get_dampener, and increment_dampener operations.

Raises ValueError on duplicate registration, updating a missing node, removing a missing node, or updating a heartbeat for an unregistered node.

Contains no scheduler logic, persistence, networking, or HTTP endpoints.

Defined in src/scheduler/registry/node_registry.py. Exported from src/scheduler/registry/__init__.py.

---

## Registration API

Thin API layer translating HTTP requests to NodeRegistry operations.

Endpoints: POST /nodes/register, GET /nodes, GET /nodes/{node_id}.

Every route takes `X-Network-Auth-Token`. Registration also takes the node's own
`X-Node-Credential` and an `X-Invite-Code` when invites exist; see `docs/API.md`.
The caller-supplied `ip_address` and `hostname` are validated (a hostname is a name,
IPv6 scope ids are refused) but are not proof of identity. `GET /nodes` and `GET /nodes/{node_id}`
expose hostnames, addresses and hardware, so they also need the operator's
`X-Operator-Token` (decision D11): every node holds the fleet token.

NodeRegistry is created in create_app() and stored on app.state. Retrieved via FastAPI dependency injection using Annotated[NodeRegistry, Depends(get_registry)].

Handlers contain no business logic. The registry is solely responsible for node management.

Defined in src/scheduler/api/nodes.py. Mounted in src/scheduler/main.py.

---

## Heartbeat API

Thin API layer receiving compute node heartbeats.

Endpoint: POST /heartbeat.

Uses NodeRegistry to store the latest heartbeat metrics for the reporting node. Requires the fleet token and, for a registered node, that node's own `X-Node-Credential` (HTTP 403 otherwise). Maps NodeRegistry ValueErrors to HTTP 404 (Not Found) when the node is unknown.

Defined in src/scheduler/api/heartbeat.py. Mounted in src/scheduler/main.py.

---

## Ingress & Rate Limiting Controls

Thin edge proxy router exposing `/api/v1/tasks/submit`:
- Asymmetric `RS256` JWT token signature validation.
- In-memory `TokenBucketLimiter` per `tenant_id` (defaults: burst 5, refill 0.5/s, set by `SCHEDULER_RATE_LIMIT_CAPACITY` / `SCHEDULER_RATE_LIMIT_REFILL_PER_SECOND`; over quota is HTTP 429). The same JWT check and limiter guard `/v1/chat/completions`. `/schedule` takes the fleet token instead, and is not rate-limited. `/infer` was removed by D20: it takes the JWT and answers 410.

---

## Scheduling Algorithm & Matchmaker Engine

### CapabilityMatchmaker

Two-stage compute node selection logic based on node capacity, status, and resource load.

**Stage 1: Constraint Filtering Matrix**
Eligible candidate nodes must satisfy:
- Hardware runtime `backend_type` matching, read from the node's verified telemetry (e.g., `ollama`, `vllm`).
- Model support matching (`model_id` in `available_models`).
- VRAM requirement matching (`min_vram_gb` against the heartbeat's `vram_available_gb`, both in GB).
- Active pulse check ($\Delta t \le 15.0\text{s}$ from last valid heartbeat).

**Stage 2: Score Ranking**
Scores eligible candidate nodes using the formula:
```python
Score = (Reliability * 100.0) - (QueueDepth * 15.0) - (CPUUtilization * 0.5)
```

Prioritizes high historical reliability, minimal queue depth, and low CPU load. Selects and returns the node with the highest score.

---

## Verification Telemetry Benchmarks

- **Test Pass Rate**: 94 / 94 Scheduler tests passing (159 / 159 total system tests).
- **Dynamic Stale Node Eviction Boundary**: $15.05\text{ seconds}$ under unannounced network drops ($\Delta t > 15.0\text{s}$).
- **Static Analysis Compliance**: 100% compliance with `ruff check`, `ruff format`, and strict `mypy` zero-type-leak verification.

---

## Inference Request API

Thin endpoint exposing the scheduling capabilities to clients.

Endpoint: POST /schedule. (POST /infer was removed by D20; it answers 410 Gone and points at `/v1/chat/completions`.)

Accepts a model request (`ScheduleRequest`) and invokes the `Scheduler` algorithm via dependency injection. Returns a `ScheduleResponse` (`node_id`, `hostname`, `ip_address`, `region`; no credential) on success, or raises HTTP 404 (Not Found) if no eligible nodes are found.

Inference goes through `POST /v1/chat/completions`, which selects a node with the
same algorithm and forwards the request over the mesh or the node's HTTP API. The
Scheduler remains a routing and coordination layer; it does not execute model
inference locally.

Defined in src/scheduler/api/schedule.py. Mounted in src/scheduler/main.py.

---

## Out of Scope (v1)

- Tensor Parallelism (not in v1)
- Pipeline Parallelism (not in v1)
- Geographic Scheduling
- Adaptive Model Placement
- Per-requester authentication on `/schedule` (it takes the fleet token; `/infer` is gone, D20)
- Persistent Database
- Metrics Dashboard
- Distributed KV Cache (not in v1)

---

## Future

Future versions will introduce adaptive scheduling, intelligent model placement, distributed inference (not in v1), and geographically aware routing.
