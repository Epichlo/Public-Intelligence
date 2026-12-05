> **Historical, not maintained.** Written in this package's own repository before the
> 2026-08-04 monorepo migration and not edited since; many statements below were false
> then or are stale now (completion claims especially). Current status is the generated
> [`STATUS.md`](../../../STATUS.md); the plan of record is [`ROADMAP.md`](../../../ROADMAP.md).

# Public Intelligence Node Status

## Repository Status

Current Version:

**v1.0.0 (Production-Ready)**

Repository State:

**Production Ready / Realized**

---

# Current Progress

## Completed

- [x] Repository initialized
- [x] Project documentation
- [x] Architectural specification
- [x] Repository Foundation (Phase 1)
- [x] Configuration (Phase 2)
- [x] Domain Models (Phase 3)
- [x] Scheduler Client (Phase 4)
- [x] Ollama Client (Phase 5)
- [x] Inference API (Phase 6)
- [x] Runtime (Phase 7)
- [x] End-to-End Demonstration (Phase 8)
- [x] Antigravity Sub-Agent Execution Governance (`AGENTS.md`)
- [x] Global P2P WAN Node Join & WAN Endpoints Configuration (Phase 4)
- [x] NAT Traversal, Bootstrap Relays & Dynamic Gossip Scouting (Phase 4)
- [ ] Pipeline Parallelism & Model Layer Sharding (Phase 4): not implemented; cut from v1. This box was ticked until 2026-11-16.
- [x] Host Installer `install.sh`, `scripts/launch_host_node.sh` daemon launcher, `public-intelligence-node` CLI entry point, sandbox SSE log streamer, and local control APIs (Phase 4.5)
- [x] Phase 4.9 Apple Silicon Hardware Profiling (`detect_apple_silicon_hardware` sysctl Unified Memory and Metal capability discovery).

---

## Current State

The Node supports automated GPU/VRAM hardware discovery, Apple Silicon Metal profiler, daemon process management, `GET /api/v1/node/telemetry`, `POST /api/v1/node/control`, Docker sandbox SSE log streaming (`GET /api/v1/sandbox/logs/stream`), CLI execution and Ollama-backed inference. This paragraph said until 2026-11-16 that split-inference boundary execution, remote split-stage validation, FP8 speculative WAN execution and KV-cache checkpointing were supported. They are not implemented: all are cut from v1. For what is built and for test counts, read the root `ROADMAP.md` and the generated root `STATUS.md`.

---

## Upcoming Features

- Autonomous Self-Improving Fabric (Phase 5)

---

# Verification Requirements

Every completed feature must successfully pass:

- Ruff
- Ruff Format
- MyPy
- Pytest

No feature is considered complete until verification succeeds.

---

# Documentation Status

Documentation reflects the current implementation.

Whenever a feature is completed, all affected documentation must be updated before the task is considered complete.

---

# Definition of Version 1.0

Version 1.0 is complete when a Node can:

- Start successfully.
- Register with the Scheduler.
- Send periodic heartbeats.
- Host one or more local AI models.
- Accept inference requests.
- Execute local inference.
- Return generated responses.
- Shut down gracefully.

At that point the Node is considered feature complete for the first Public Intelligence prototype.
