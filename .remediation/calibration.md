# Calibration

**20 of 20 injected defects caught.** Threshold 18/20 — **PASS**.

- Reader: Opus, one lens per pass, whole-file units, 180 dispatches.
- Threshold raised from the protocol's 16/20 because the reader is Opus, not Haiku.
- A defect counts as caught when any lens flagged a line within ±3 of the injection, in the right file.
- 19 of 20 caught were flagged by the lens matching the defect's own class; the rest by another lens.

## Result by class

| class | caught | missed |
|---|---:|---:|
| concurrency | 3 | 0 |
| config | 2 | 0 |
| contract | 2 | 0 |
| correctness | 2 | 0 |
| dead | 2 | 0 |
| failure | 2 | 0 |
| security | 3 | 0 |
| state | 2 | 0 |
| test_integrity | 2 | 0 |

## Is the criterion loose enough to catch noise?

A catch inside a window covering half the file would not be evidence of detection, so the criterion is measured rather than assumed.

- Lines flagged by some lens (±3 windows, unioned): **2945 of 6213** = **47.4%** of the calibration source.
- A randomly placed defect would therefore be 'caught' about 50% of the time, scoring ~9.9/20 by chance alone.
- Probability that random placement reaches the 18/20 threshold: **0.02%** (exact Poisson-binomial, not sampled).

Tightening the criterion, which the chance baseline cannot survive:

| criterion | score |
|---|---:|
| ±3 lines, any lens (headline) | 20/20 |
| exact line, any lens | 20/20 |
| ±3 lines, lens matching the defect's class | 19/20 |
| exact line, lens matching the defect's class | 19/20 |

The headline number is the protocol's. The bottom row is the one that rules out saturation: it requires the right lens to name the right line.

## Misses

None.

## Catches

- **CAL-01** (test_integrity) `tests/test_ci_rest_fallback.py:251` — found by `contract` at line 251, confidence high
- **CAL-02** (test_integrity) `packages/node/tests/test_hardware_profile.py:124` — found by `correctness` at line 124, confidence high
- **CAL-03** (state) `experimental/node/transport.py:330` — found by `concurrency` at line 330, confidence high
- **CAL-04** (dead) `packages/scheduler/src/scheduler/registry/node_registry.py:400` — found by `contract` at line 400, confidence high
- **CAL-05** (correctness) `packages/scheduler/src/scheduler/core/credit_ledger.py:135` — found by `contract` at line 135, confidence high
- **CAL-06** (dead) `packages/node/src/node/models/inference.py:31` — found by `contract` at line 31, confidence high
- **CAL-07** (concurrency) `packages/node/src/node/clients/mesh_inference_server.py:118` — found by `concurrency` at line 118, confidence high
- **CAL-08** (correctness) `experimental/node/quantization.py:22` — found by `contract` at line 22, confidence high
- **CAL-09** (contract) `packages/scheduler/src/scheduler/core/canary.py:192` — found by `contract` at line 192, confidence high
- **CAL-10** (contract) `packages/node/src/node/models/sharding.py:206` — found by `config` at line 206, confidence high
- **CAL-11** (failure) `packages/node/tests/test_mesh_inference_server.py:337` — found by `concurrency` at line 337, confidence high
- **CAL-12** (failure) `packages/node/tests/test_m2_adversarial.py:82` — found by `concurrency` at line 82, confidence high
- **CAL-13** (state) `packages/scheduler/tests/test_openai_gateway.py:59` — found by `concurrency` at line 59, confidence high
- **CAL-14** (concurrency) `packages/scheduler/src/scheduler/core/invites.py:192` — found by `concurrency` at line 192, confidence high
- **CAL-15** (concurrency) `experimental/scheduler/consensus.py:235` — found by `concurrency` at line 235, confidence high
- **CAL-16** (security) `packages/scheduler/src/scheduler/core/zenoh_router.py:224` — found by `contract` at line 224, confidence high
- **CAL-17** (config) `packages/scheduler/src/scheduler/api/batch.py:53` — found by `contract` at line 53, confidence low
- **CAL-18** (config) `packages/scheduler/src/scheduler/core/config.py:63` — found by `config` at line 63, confidence medium
- **CAL-19** (security) `packages/scheduler/src/scheduler/core/node_dispatch.py:178` — found by `correctness` at line 178, confidence high
- **CAL-20** (security) `packages/shared/src/pi_shared/mesh_protocol.py:263` — found by `config` at line 263, confidence high

## Run health

- dispatches with a reply: 180
- malformed (unparseable JSON): 0
- workers that asked for another file (`need`): 3
- total candidates returned: 1139
- candidates not matching an injected site: 984

The last number is **not** a false-positive count. The calibration files are real source, so a candidate outside the key is either a genuine pre-existing defect in this repository or noise, and only adjudication separates them. The smoke dispatch alone surfaced an unbounded allocation in `quantization.py` that no one planted.

## What this does and does not establish

The orchestrator wrote the injector, so it is not blind to the *catalogue* of mutation kinds. It is blind to the *selection*: the seed comes from `os.urandom`, sites are shuffled, and the injector prints only per-class counts and the set of touched files — never a line, never a file/class pairing. The key is read by this script and never by the agent.

That is weaker than a key written by an independent party. It is stronger than self-scoring. Stated here rather than glossed.

