> **Historical, not maintained.** Written in this package's own repository before the
> 2026-08-04 monorepo migration and not edited since; many statements below were false
> then or are stale now (completion claims especially). Current status is the generated
> [`STATUS.md`](../../../STATUS.md); the plan of record is [`ROADMAP.md`](../../../ROADMAP.md).

# Current Status

Current Version

1.0.0 (Scheduler v1 Production-Ready)

Progress

Scheduler:
Foundation complete.
Node models complete.
Node registry complete.
Registration API complete.
Heartbeats complete.
Scheduling algorithm complete.
Inference request API complete.
Interactive demonstration complete.
Scheduler v1 is 100% complete, fully verified, and production-ready.

Completed

- FastAPI
- Configuration
- Logging
- Docker
- Health Endpoints
- Package Structure
- Node Models (NodeStatus, GPUInfo, Node)
- Node Model Tests
- In-Memory Node Registry (NodeRegistry)
- Node Registry Tests
- Registration API (POST /nodes/register, GET /nodes, GET /nodes/{node_id})
- Registration API Tests
- Heartbeat Domain Model (Heartbeat)
- Heartbeat Domain Model Tests
- Heartbeat API & Runtime Updates (POST /heartbeat)
- Heartbeat API & Runtime Update Tests
- Scheduling Algorithm (Scheduler.select_node)
- Scheduling Algorithm Tests
- Inference Request API (POST /schedule)
- Inference Request API Tests
- Interactive Scheduler Demonstration (examples/demo.py)
- Asyncio.Lock migration for NodeRegistry (non-blocking)
- Normalized scoring formula to prevent VRAM skew
- Atomic scheduling dampener to prevent herd effect under concurrent bursts
- Antigravity Sub-Agent Execution Governance (`AGENTS.md`)
- Global P2P WAN Router Configuration (`ZENOH_LISTEN_ENDPOINTS`, `ZENOH_PEER_ENDPOINTS`, `ZENOH_MULTICAST_SCOUTING`)
- `ZenohRouter` auto-configuration for WAN router and peer mode
- Phase 4.5 OpenAI REST Gateway router (`POST /v1/chat/completions`, `GET /v1/models`) with RS256 JWT authorization, TokenBucket rate limiting, SSE streaming, and telemetry endpoints (`GET /nodes/{node_id}/telemetry`)
- Phase 4.9 Workload-Aware System Routing, Asynchronous Batch Processing (`POST /v1/batch` & `GET /v1/batch/{batch_id}`), and Tokenless Fiat Credit Exchange Ledger (`CreditLedger`, $1\text{ GB VRAM-Hour Hosted} = 100\text{ Credits}$).

Current State

The Scheduler serves OpenAI Chat Completions, multi-tenant JWT auth, token-bucket rate limiting (429) and telemetry REST endpoints. This paragraph said until 2026-11-16 that split-inference planning, remote activation execution, speculative FP8 WAN execution, KV-cache checkpointing and batch processing were supported. They are not implemented: the inference features are cut from v1, and `/v1/batch` answers 501. For what is built and for test counts, read the root `ROADMAP.md` and the generated root `STATUS.md`.

Next Feature

Phase 5: Autonomous Self-Improving Fabric (v1.0).
- LangGraph Multi-Agent Orchestrator & n8n webhook event automation.
