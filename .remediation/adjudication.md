# Adjudication

Design: `specs/audit-adjudication.md`. Why it exists: the ledger decides what Phase 2
fixes, and a candidate wrongly rejected is never looked at again.

## Calibration — the gate

The judge re-adjudicated every candidate the phase-1 readers raised against the 20
files carrying injected defects (`calibration-key.json`), against the mutated tree.
A defect counts as kept when a candidate within ±3 lines of it is **confirmed**.

| run | prefix | kept | threshold | candidates | final verdicts |
|---|---|---:|---:|---:|---|
| v1 | original | **19/20** | 18 | 1,139 | 11% left as `need` (no second look existed) |
| v2 | + reachability rule, + `need` second look | **20/20** | 18 | 1,139 | all 1,139 terminal |

**Gate: PASS on v2**, the prefix the main run uses. v1 is archived under
`adjudication/calib-v1-*` rather than overwritten: a gate is the score of the prefix
that runs, and v1 passed with a failure mode worth recording.

v2 final verdicts: confirmed 437, duplicate 379, rejected 292, unresolved 31.

### What v1 taught

- **CAL-17 was rejected on reachability.** A zeroed default on a public model was
  rejected because nothing in its own file constructed the model. One file cannot
  show its callers. The prefix now says a path you cannot see being taken is not a
  refuted path; v2 confirmed CAL-17.
- **`need` was 11% of verdicts** — contract claims whose truth lives in the other
  file. Each now gets one second look with that file attached; what is still open is
  `unresolved` and enters the ledger visibly rather than vanishing.

### What the follow-up round taught (bookkeeping, not the judge)

- A planned second look was being counted as an answered one. When a session limit
  cut the round short, 103 candidates were filed `unresolved` without the judge ever
  seeing the file it asked for. Decisions now come from a candidate's latest batch
  and whether that batch actually answered.
- All-or-nothing parsing discarded 19 real verdicts because the judge skipped one
  candidate, twice. A reply that only skips is now recorded for what it answered.

Both were repaired in the calibration data with assertions that the removed rows were
exactly the ones the old rules wrote. Both are covered by tests.

### The judge is not deterministic

On the 1,092 candidates both runs judged, v1 and v2 agreed on 849 (78%). Most
disagreement is `need` in v1 resolving to a verdict in v2, which is the intended
change. But **confirmed↔rejected flipped on 40 (3.7%)** — 24 rejected→confirmed, 16
confirmed→rejected. Some of that is the prefix change; some is sampling. It is the
measured reason the second-opinion pass re-judges a sample of rejections rather than
trusting a single verdict.

**Blindness.** The orchestrator read two key entries early (CAL-01, CAL-02) and
inspected CAL-17's verdicts after v1 scored it lost. The v2 change is a general rule
about single-file reachability, not a rule about CAL-17's file; it is stated here so
the 20/20 can be weighed with that in view.
