# Public Intelligence

**One OpenAI-compatible endpoint over the machines you already own.** Point a
Scheduler at a workstation, a lab box and a laptop at home; developers call one
authenticated `/v1/chat/completions`, and each request is routed to a machine that has
the model, over a session that machine opened itself.

[![CI](https://github.com/Epichlo/Public-Intelligence/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Epichlo/Public-Intelligence/actions/workflows/ci.yml)
![version](https://img.shields.io/badge/version-1.1.0-e87a2a)
[![licence](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)

![A home host behind a simulated NAT serves a real model over the mesh](docs/media/demo.gif)

▶ **[Watch the 2½-minute demo (MP4, 1080p)](https://github.com/Epichlo/Public-Intelligence/raw/main/packages/website/public/media/demo.mp4)**:
every frame is the real software running on one machine. The NAT in it is simulated
with Linux network namespaces. Website: **[epichlo.github.io/Public-Intelligence](https://epichlo.github.io/Public-Intelligence/)**.

> **Status: finished at v1.1.0.** This was built as a learning project and is not
> maintained further. It works, within the limits below, and nobody uses it. Why it
> stopped is in [`docs/LESSONS.md`](docs/LESSONS.md); it is the most useful file here.

---

## What it does

- **OpenAI-compatible gateway.** `/v1/chat/completions` (streamed over SSE, or not)
  and `/v1/models`, behind RS256 JWT credentials scoped to a tenant. The stock `openai`
  Python package works unchanged: set `OPENAI_BASE_URL` and a key.
- **Hosts dial out.** Each node opens an authenticated [Zenoh](https://zenoh.io) session
  to the Scheduler, and requests and streamed tokens come back down that session, so
  the Scheduler never has to reach the host. That is what lets a host sit behind a
  NAT. It is measured across a kernel NAT on every gate run; a consumer router or an
  ISP's NAT has not been crossed yet.
- **Matchmaking on measured hardware.** Nodes report the CPU, RAM, GPU and Ollama
  models they actually have; nothing is assumed. A CPU-only node is a valid node.
- **Metering and credits.** Every request is metered per node (tokens, latency,
  result) without storing prompt or completion text, and the host is credited. Credits
  are an accounting unit, not money.
- **Persistence where it matters.** Registry, credentials, the credit ledger, the usage
  meter and invites live in SQLite and survive a restart. Heartbeats and mesh
  reachability are deliberately not restored: *persist facts, not observations.*
- **A host dashboard and a playground** (Next.js 16 / React 19): live telemetry, what
  this machine has contributed, start and stop, and a streaming chat against the
  gateway. The browser never holds a service credential; same-origin routes do.
- **One-command host install** (`install.sh`, `install.ps1`) that registers the node
  and says so, or says why not.

## Architecture

```mermaid
flowchart LR
    dev["Developer<br/>openai SDK · curl"] -->|"HTTPS · JWT<br/>/v1/chat/completions"| gw

    subgraph sched["Scheduler (FastAPI)"]
        gw["OpenAI-compatible gateway"] --> mm["Matchmaking · metering<br/>credit ledger"]
        mm --- db[("SQLite")]
        mm --> zr["Zenoh router"]
    end

    subgraph host["Host machine: home, lab or office"]
        node["Node agent (FastAPI)"] --> ollama["Ollama"]
        dash["Dashboard (Next.js)"] --> node
    end

    node ==>|"1 · node opens an outbound,<br/>authenticated Zenoh session"| zr
    zr -.->|"2 · requests and streamed tokens<br/>come back down that session"| node
```

| Package | What it is |
|---|---|
| [`packages/scheduler`](packages/scheduler) | FastAPI control plane: registry, matchmaking, OpenAI gateway, Zenoh router, metering |
| [`packages/node`](packages/node) | FastAPI host agent: telemetry, local control API, Ollama proxy over HTTP and the mesh |
| [`packages/shared`](packages/shared) | The mesh protocol and envelope auth both services must agree on byte for byte |
| [`packages/website`](packages/website) | Next.js dashboard, playground and public pages |

Mesh messages that change registry state are AES-256-GCM envelopes keyed on the
node's own credential; an unauthenticated signal may speed up a check but never
writes.

## Performance

The same streamed completion, 7 times each, sent to Ollama directly and through the
gateway (which dispatches to a node over the mesh). Everything ran on one machine,
so this is the software's overhead, not a network's. 4 vCPU Intel Xeon @ 2.30 GHz,
15.7 GB RAM, no GPU. Medians.

| Model | Path | Time to first token | Decode rate |
|---|---|---:|---:|
| llama3.2:1b | direct Ollama | 112 ms | 30.3 tok/s |
| llama3.2:1b | through the gateway | 126 ms | 29.4 tok/s |
| qwen2.5:0.5b | direct Ollama | 76 ms | 44.2 tok/s |
| qwen2.5:0.5b | through the gateway | 91 ms | 45.9 tok/s |

The gateway adds about 15 ms to the first token and nothing measurable to decoding.
Raw results: [`docs/benchmarks/cpu-2026-12-10.json`](docs/benchmarks/cpu-2026-12-10.json);
reproduce with [`scripts/bench.py`](scripts/bench.py).

## Quickstart

[`docs/QUICKSTART.md`](docs/QUICKSTART.md) walks an operator, a host and a developer
through it. The short version, on one machine with Ollama running:

```bash
git clone https://github.com/Epichlo/Public-Intelligence.git && cd Public-Intelligence
python3 -m venv .venv
.venv/bin/python -m pip install -e packages/shared -e packages/scheduler -e packages/node
.venv/bin/python scripts/setup_coordinator.py      # tokens, signing keys, database path
(cd packages/scheduler && ../../.venv/bin/python -m scheduler.main)
```

Then host a node with `./install.sh --start`, mint a developer key with
`scripts/mint_token.py`, and call it like any OpenAI endpoint:

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="<your key>")
reply = client.chat.completions.create(
    model="llama3.2:1b", messages=[{"role": "user", "content": "Hello"}]
)
```

## How it was built

- **One gate.** [`scripts/verify.sh`](scripts/verify.sh) is the only definition of
  "does this pass": ruff, strict mypy, bandit, about 2,900 Python tests and 530 website
  tests, a real-browser walkthrough of the dashboard, the NAT harness, and the
  installer run against a throwaway tree. CI runs that script and nothing else, on
  Linux, macOS and Windows × Python 3.11, 3.12 and 3.14, plus a Windows installer job,
  a two-node Docker Compose job and a fresh-clone job.
- **Ratchets, not promises.** Tests fail if an unauthenticated route appears, if a
  doc claims a feature that was cut, if a NAT claim goes unqualified, if CI grows a
  second list of checks, or if the website quotes a number nobody measured.
- **Decisions with their costs.** [`docs/decisions/`](docs/decisions/README.md)
  records 26 decisions (D1–D27), each with what it cost and what changed in the code.
  [`docs/PREMISES.md`](docs/PREMISES.md) lists every load-bearing assumption with what
  would falsify it.
- **Claims are separated from evidence.** An agent's beliefs go to `zones/claimed/`;
  only the gate writes `zones/verified/`, because writing it requires having run the
  checks.
- **The demo is reproducible.** [`scripts/demo/`](scripts/demo) records the video
  from the running system: terminal scenes are captured as timed output and replayed
  frame by frame, the browser scene is a real Chrome screencast.

## Limitations

Stated plainly, because they are real:

- **No real router crossed.** NAT traversal is proven across a kernel NAT built from
  Linux network namespaces, on every gate run. A consumer router, an ISP's NAT, or
  carrier-grade NAT has not been tested yet, and neither has real latency or loss.
- **No TLS in front of the Scheduler** in any tested setup (ROADMAP N3); off a local
  network, put one in front of it.
- **Split inference is not implemented.** Each request runs whole on one node; the
  gateway answers `501` to a split-inference request rather than fake one.
- **A cold model can miss the first-reply window.** The Scheduler waits 5 s for a
  node's first reply over the mesh (`SCHEDULER_MESH_INFERENCE_FIRST_REPLY_TIMEOUT`).
  Loading a model on a slow CPU takes longer, so the first request after a cold start
  can fail; keep models loaded, or raise the setting.
- **No users and no economics.** Serving from owned hardware costs roughly 15× a
  commodity API per token (`scripts/economics.py`), and no one has asked for
  cross-party pooling. That is why the project stopped.
- No content filtering, no quota-grade rate limiting, no backups, no JWT revocation,
  and nothing verifies a node ran the model it claims.

## Repository layout

| Path | What it is |
|---|---|
| `packages/` | The four packages above |
| `scripts/` | The gate, the NAT and browser harnesses, the benchmark, the demo recorder |
| `docs/` | Quickstart, operating guide, decisions, premises, [lessons](docs/LESSONS.md) |
| `specs/` | One document per change: what it does, why, and what is out of scope |
| `zones/` | `claimed/` is what an agent believed; `verified/` is what the gate measured |
| `ROADMAP.md` | The plan of record, ending at the "Finish line — v1.1.0" section |

## Licence

[Apache-2.0](LICENSE). Security reports: [`SECURITY.md`](SECURITY.md).
