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

**Gate: PASS on v2**, the prefix the main run uses — *but see "Corrections after independent verification" below: a random confirmer would also clear this bar.* v1 is archived under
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

## Primary run — complete 2026-10-16

All 11,753 candidates have a terminal verdict (`adjudicate.py stats`: unaccounted 0):
confirmed 4,816 · rejected 2,439 · duplicate 4,011 · unresolved 484 · stale 3.

Unresolved means the judge could not decide from what it was given, either because
it named a file that does not exist under any resolvable name, or because a second
look with the requested file attached asked for yet another one (claims spanning
three or more files). These go into the ledger as `unresolved`: visible, not rejected.

## Clean-unit resampling — THE NET HAS A HOLE

36 empty (unit, lens) pairs, 3 per 50 units, seeded, went to a fresh reader. **6 of
12 groups failed** (0, 1, 2, 4, 9, 10), including groups 0–2 and 9–10 consecutively, so the NEXT.md rule
fires: phase 1's "nothing found" cannot be taken at face value.

| file kind | pairs resampled | pairs with a confirmed miss |
|---|---:|---:|
| agent / historical notes | 13 | 3 |
| other docs | 6 | 1 |
| code | 12 | 1 |
| tests | 5 | 1 |

The 13 confirmed misses were 3 medium and 10 low, none high. The code and test
misses (`scripts/watch_scheduler.py` concurrency, `test_heartbeat.py` weak
assertions) do not point at a defective lens definition. A second read simply saw
what the first did not. That is sampling noise, and it is fixed by reading again,
not by rewording a lens.

**Response:** every one of the 588 empty code and test pairs gets a second,
independent read (571 after the 17 already resampled); their candidates go through
the same adjudication.

**Known gap, not a pass:** the 802 empty pairs over agent briefings and historical
notes (`.agents/`, `docs/historical/`) are NOT re-read. Measured miss rate there is
about 3 in 13. They are records of past work, not shipped behaviour, so a defect in
one is a wrong sentence about history. Recorded here so the ledger is never read as
covering them fully.

Per group (primary verdicts on the resample candidates; `followup.py report`):

| group | result | verdicts |
|---:|---|---|
| 0 | fail | 3 confirmed, 1 rejected, 2 duplicate |
| 1 | fail | 1 confirmed, 2 rejected |
| 2 | fail | 4 confirmed, 1 duplicate |
| 3 | pass | none raised |
| 4 | fail | 1 confirmed, 1 rejected |
| 5 | pass | none raised |
| 6 | pass | none raised |
| 7 | pass | 2 rejected |
| 8 | pass | none raised |
| 9 | fail | 2 confirmed |
| 10 | fail | 2 confirmed |
| 11 | pass | none raised |

*Corrected 2026-10-31: this section first said "7 of 12"; the independent verifier
counted 6, and the table confirms 6.*

**Re-read yield:** the 571 re-read code/test pairs raised 83 candidates: 33
confirmed (29 low, 4 medium, 0 high), 36 rejected, 10 unresolved, 4 duplicate.

## Second opinions — the rejection limit tripped

Sampled so far: high confirmations overturned 0 of 105, medium 1 of 31, low 6 of 80.
**Rejections overturned 15 of 64 (23%), against the spec's 10% limit.**

The 15 were 14 low and 1 medium (a real one: `runtime.py` `stop()` re-raises a
background task's exception and skips the rest of shutdown). Most are judgment calls
on whether a true but documented limitation is a defect; the prefix says it is (confirm
it at low), and the first judge sometimes did not follow that.

**Departure from the spec, deliberately:** the spec said revise the prefix and
re-judge rejections in the affected lenses. Instead, **every rejection (2,424) gets an
independent second verdict.** Rewording the prefix would be a guess and would void
the 20/20 calibration; a second judgement on each rejection is a measurement. A
rejection the second judge overturns, or cannot decide, enters the ledger as
`disputed`, not as a silent rejection. Second-opinion `need` verdicts get the same
second look with the requested file as primary ones.

## Final — adjudication complete 2026-10-31

`adjudicate.py stats`: 11,836 candidates, **unaccounted 0, need 0**, both job queues
empty. Primary verdicts: confirmed 4,849 · rejected 2,475 · duplicate 4,015 ·
unresolved 494 · stale 3.

**Second opinions (census, not sample, for rejections):** every one of the 2,475
rejections has an independent second verdict — 1,987 upheld, 306 overturned, 68
undecided, 114 duplicate. Overturned or undecided rejections are in the ledger as
`disputed`. Confirmations held: high 0 of 152 overturned, medium 4 of 221, low 46
of 593.

**Ledger** (`build_ledger.py`): 6,643 rows = 920 tool + 6 observed + 5,717
adjudicated. The 5,717 reconcile exactly with `stats`:

| state | high | medium | low |
|---|---:|---:|---:|
| open | 166 | 1,356 | 3,277 |
| disputed | 2 | 105 | 317 |
| unresolved | — | 494 | — |

Open high by file kind: code 76 (35 of them in `experimental/`, cut from v1),
tests 28, docs 28, notes 34. **In shipped, non-document files: 69 high, 744 medium.**

## Corrections after independent verification (2026-10-31)

The `independent-verifier` agent returned FAIL. Its findings, and what was done:

- **Calibration proves little.** Per defect, against each file's confirm rate:

  | defect | class | candidates ±3 | on exact line | confirmed on exact line | file confirm rate |
  |---|---|---:|---:|---:|---:|
  | CAL-01 | test_integrity | 6 | 6 | 1 | 26% |
  | CAL-02 | test_integrity | 5 | 5 | 2 | 23% |
  | CAL-03 | state | 7 | 7 | 1 | 57% |
  | CAL-04 | dead | 6 | 5 | 1 | 41% |
  | CAL-05 | correctness | 3 | 3 | 1 | 39% |
  | CAL-06 | dead | 6 | 5 | 1 | 46% |
  | CAL-07 | concurrency | 7 | 6 | 1 | 33% |
  | CAL-08 | correctness | 8 | 4 | 1 | 27% |
  | CAL-09 | contract | 5 | 5 | 2 | 33% |
  | CAL-10 | contract | 6 | 6 | 2 | 46% |
  | CAL-11 | failure | 11 | 10 | 1 | 32% |
  | CAL-12 | failure | 15 | 8 | 2 | 26% |
  | CAL-13 | state | 18 | 9 | 1 | 26% |
  | CAL-14 | concurrency | 8 | 8 | 1 | 27% |
  | CAL-15 | concurrency | 10 | 4 | 1 | 56% |
  | CAL-16 | security | 9 | 6 | 1 | 38% |
  | CAL-17 | config | 3 | 3 | 1 | 31% |
  | CAL-18 | config | 6 | 4 | 1 | 39% |
  | CAL-19 | security | 6 | 5 | 1 | 54% |
  | CAL-20 | security | 10 | 7 | 1 | 48% |

  All 20 have a confirmed candidate on the exact mutated line. But **a judge confirming
  at random, at each file's own rate, would be expected to keep 18.5/20 under the ±3
  criterion and 17.8/20 even on the exact line**. The threshold of 18 is therefore
  not a meaningful bar: the calibration shows the judge does not miss injected
  defects, but cannot distinguish it from an indiscriminate confirmer. The stronger
  evidence of judge quality is the second-opinion census below: an independent judge
  overturned 0 of 152 high confirmations and 4 of 221 medium. **Ledger precision is
  not independently measured**; that is why every model finding is `repro:
  static-only` and Phase 2 must confirm before fixing.
- **One candidate had two primary terminal verdicts.** `C-8d0741b1c0` was settled
  `unresolved` by the bookkeeping, then retried from an escalated batch and
  confirmed. `select_followups` now treats a bookkeeping-settled verdict as final
  (test added, seen red). The placeholder `unresolved` row was removed and the judge's
  verdict kept; ledger counts are unchanged because `confirmed` was already latest.
- **`resolve()` and `load_adjudicated` had no tests**, so making them drop disputed,
  overturned or unresolved rows left every test green. `resolve_rows` is now a pure,
  tested function; `load_adjudicated`, the requested-file packet block and the
  recorder's origin tag have tests. Each was shown to fail under the breakage the
  verifier used, then restored.
- **Second-opinion coverage of confirmations was larger than the stated 5%**: 225 of
  1,360 medium and 601 of 3,323 low were re-judged. Re-planning after the primary set
  grew changed which rows were drawn, contrary to a code comment. More checking than
  planned, so harmless, but stated.
- **The ledger rebuilds identically only from this checkout path.** 522 `tool:ruff`
  rows get different ids elsewhere, because `raw/ruff-extended.json` stores absolute
  paths. This predates adjudication and does not affect model rows. It is recorded,
  not fixed.
