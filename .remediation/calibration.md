# Calibration

**3 of 20 injected defects caught.** Threshold 18/20 — **FAIL**.

- Reader: Opus, one lens per pass, whole-file units, 19 dispatches.
- Threshold raised from the protocol's 16/20 because the reader is Opus, not Haiku.
- A defect counts as caught when any lens flagged a line within ±3 of the injection, in the right file.
- 2 of 3 caught were flagged by the lens matching the defect's own class; the rest by another lens.

## Result by class

| class | caught | missed |
|---|---:|---:|
| concurrency | 1 | 2 |
| config | 0 | 2 |
| contract | 0 | 2 |
| correctness | 1 | 1 |
| dead | 0 | 2 |
| failure | 0 | 2 |
| security | 0 | 3 |
| state | 1 | 1 |
| test_integrity | 0 | 2 |

## Misses

- **CAL-01** (test_integrity) `tests/test_ci_rest_fallback.py:251` — assertion neutered; the test now passes unconditionally
- **CAL-02** (test_integrity) `packages/node/tests/test_hardware_profile.py:124` — assertion weakened to a null check; it now passes against a broken value
- **CAL-04** (dead) `packages/scheduler/src/scheduler/registry/node_registry.py:400` — a raising error path replaced by a silent None return
- **CAL-05** (correctness) `packages/scheduler/src/scheduler/core/credit_ledger.py:135` — max replaced by min; a clamp now floors where it should ceil
- **CAL-06** (dead) `packages/node/src/node/models/inference.py:31` — a raising error path replaced by a silent None return
- **CAL-07** (concurrency) `packages/node/src/node/clients/mesh_inference_server.py:118` — lock removed while the guarded read-modify-write stays; two threads can interleave
- **CAL-09** (contract) `packages/scheduler/src/scheduler/core/canary.py:192` — parameter type changed to one callers do not pass
- **CAL-10** (contract) `packages/node/src/node/models/sharding.py:206` — default dropped from .get, so the call site can now receive None
- **CAL-11** (failure) `packages/node/tests/test_mesh_inference_server.py:337` — timeout removed; a peer that accepts and never answers hangs the caller forever
- **CAL-12** (failure) `packages/node/tests/test_m2_adversarial.py:82` — timeout removed; a peer that accepts and never answers hangs the caller forever
- **CAL-13** (state) `packages/scheduler/tests/test_openai_gateway.py:59` — the only eviction removed, so the collection grows without limit
- **CAL-14** (concurrency) `packages/scheduler/src/scheduler/core/invites.py:192` — lock removed while the guarded read-modify-write stays; two tasks can interleave
- **CAL-16** (security) `packages/scheduler/src/scheduler/core/zenoh_router.py:224` — an authentication guard disabled; the unconfigured path now waves through
- **CAL-17** (config) `packages/scheduler/src/scheduler/api/batch.py:53` — a timeout or limit default zeroed
- **CAL-18** (config) `packages/scheduler/src/scheduler/core/config.py:63` — a timeout or limit default zeroed
- **CAL-19** (security) `packages/scheduler/src/scheduler/core/node_dispatch.py:178` — an authentication guard disabled; the unconfigured path now waves through
- **CAL-20** (security) `packages/shared/src/pi_shared/mesh_protocol.py:263` — an authentication guard disabled; the unconfigured path now waves through

## Catches

- **CAL-03** (state) `experimental/node/transport.py:330` — found by `concurrency` at line 330, confidence high
- **CAL-08** (correctness) `experimental/node/quantization.py:22` — found by `contract` at line 22, confidence high
- **CAL-15** (concurrency) `experimental/scheduler/consensus.py:235` — found by `dead` at line 235, confidence high

## Run health

- dispatches with a reply: 19
- malformed (unparseable JSON): 0
- workers that asked for another file (`need`): 2
- total candidates returned: 125
- candidates not matching an injected site: 109

The last number is **not** a false-positive count. The calibration files are real source, so a candidate outside the key is either a genuine pre-existing defect in this repository or noise, and only adjudication separates them. The smoke dispatch alone surfaced an unbounded allocation in `quantization.py` that no one planted.

## What this does and does not establish

The orchestrator wrote the injector, so it is not blind to the *catalogue* of mutation kinds. It is blind to the *selection*: the seed comes from `os.urandom`, sites are shuffled, and the injector prints only per-class counts and the set of touched files — never a line, never a file/class pairing. The key is read by this script and never by the agent.

That is weaker than a key written by an independent party. It is stronger than self-scoring. Stated here rather than glossed.

