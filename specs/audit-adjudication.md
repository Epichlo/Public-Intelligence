# Spec: audit adjudication — from 11,665 candidates to a ledger of real defects

## The goal this serves (read first)

The audit exists so that **the real defects in this repository get found and fixed**.
Phase 1 was built for recall: readers were told to over-report, and they did —
11,665 candidates over 69,933 lines. Most of those are not defects. Phase 2 fixes
what is in `ledger.jsonl`, so the ledger is what decides what gets fixed.

Adjudication has two ways to fail, and they are not equally visible:

- **Letting noise in** is visible — Phase 2 opens a finding, reads the code, and
  finds nothing wrong. Wasteful, self-correcting.
- **Throwing a real defect out** is invisible. A rejected candidate is never looked
  at again, so the recall phase 1 paid for (calibrated 20/20) is silently lost.

So the adjudicator is held to the same standard as the readers: it is **calibrated
against known-real defects before it runs**, and its rejections are **sampled and
re-judged** while it runs. A verdict is a measurement, not an opinion we take on
trust. Quality is the only priority; tokens are not a budget (decision of
2026-09-05, commit 4b402c6).

## What this does

Every phase-1 candidate gets exactly one recorded verdict — confirmed, rejected,
duplicate, or stale — from a cold Opus adjudicator that is shown the whole file the
reader saw. Confirmed findings are promoted into `ledger.jsonl` by `build_ledger.py`,
with a severity. Rejections are kept with a one-line reason. Before the main run, the
adjudicator must re-confirm the 20 injected calibration defects; during it, a sample
of its verdicts is independently re-judged and the disagreement rate is reported.

## Design decisions

**D-A1. The adjudicator sees the whole file, not ±10 lines.** `NEXT.md` said "its
snippet and ±10 lines — never a file, never the repo." The *never the repo* half is
kept: the adjudicator has no tools and cannot explore. The *±10 lines* half is
dropped for the reason commit 4b402c6 dropped 200-line slices for readers: a window
shows a function body without its signature, so a judge cannot tell a wrong operator
from a correct one applied to arguments it never saw. Contract, state and dead-code
claims are unjudgeable from a window by construction. The file is the unit the
reader already saw; giving the judge less evidence than the accuser is backwards.

**D-A2. Batches are per file, at most 20 candidates, all lenses together.**
Grouping by file means the file is in the packet once, and the adjudicator sees the
nine lenses' claims about the same line side by side, which is where duplicates are
recognisable. A file with more than 20 candidates is split into line-ordered chunks.

**D-A3. Skeptical by default, but rejection must be argued.** The adjudicator
confirms only a defect that follows from the code shown and whose consequence is
reachable. A rejection must name *why* in terms of the code ("line 88 already checks
`None` before the dereference"), not a generic "unlikely". A reason that does not
cite code is treated as a malformed verdict.

**D-A4. Stale claims are settled without a model — but only in changed files.** The
source tree has barely moved since `remediation/baseline`. For files that differ
between the baseline and HEAD, a candidate whose `snippet` is not within ±3 lines of
`line` is settled `stale`. In an unchanged file the same miss means the reader
paraphrased the snippet, not that the code moved, so it goes to the model: settling
it as stale would bury a possibly-real defect where nobody looks again.

**D-A8. `need` gets a second look; what is still open is `unresolved`, not rejected.**
Measured on calibration v1: 11% of verdicts were `need`, overwhelmingly contract
claims whose truth lives in the other file. That is where cross-file defects are,
so they cannot be left open. A `need` candidate is re-judged once with the requested
file attached. A second `need`, a request for a file that does not exist, or a batch
whose reply was malformed twice is settled `unresolved` and enters the ledger in
that state (severity medium, visibly not judged) for Phase 2 to settle by running it.

**D-A9. "Nothing in this file calls it" is not a refutation.** Calibration v1 lost
CAL-17 this way: a zeroed default on a public model was rejected because no code in
its own file constructed the model. The prefix now says that reachability can only
refute a defect when the file itself proves no caller anywhere can reach it.

**D-A5. One copy of the machinery.** Dispatch, the circuit breaker, self-describing
failure artifacts and the supervisor are reused from phase 1 by parameterising them
on the renderer and job list — not forked. Phase 1's machinery is what survived
nine kinds of failure; a copy would have to relearn each one.

**D-A6. Candidate identity is a content hash.** `C-` + sha256 of
`unit_id|lens|line|claim`, first 10 hex. `candidates.jsonl` is never rewritten;
`adjudicated.jsonl` is append-only and keyed on that id. Ingestion is idempotent the
same way phase 1's is.

**D-A7. Disagreement is kept, not resolved by fiat.** A confirmed high-severity
finding whose second opinion rejects it enters the ledger with `state: disputed` —
visible to Phase 2, not silently dropped and not silently trusted.

## Steps

### 0. Close phase 1's open queues (so adjudication sees everything)

- **Escalations (21).** Every one is a reader's `need` request. Re-dispatch each
  (unit, lens) with the requested file appended as a second, labelled source block.
  `dispatch.py packet` gains `--with <path>`. Replies are ingested by the normal
  recorder. A second `need` from the same pair is recorded and not retried.
- **Clean-unit sampling.** 1,472 (unit, lens) replies came back empty. In unit order,
  per group of 50 units, re-dispatch 3 empty pairs (seeded selection, seed recorded)
  to a fresh reader with the identical packet. New candidates are tagged
  `resample: true` and adjudicated like any other. A group *fails* if one of its
  re-audits yields a candidate that adjudication confirms. Two consecutive failing
  groups means the net has a hole (NEXT.md rule): the run reports it and the lens
  examples are revised before the ledger is called complete.

### 1. Adjudicator calibration — the gate

- Regenerate the mutated calibration tree from `calibration-key.json` (seeded,
  `calibrate_inject.py`), take the candidates in `calibration-out/`, batch them
  exactly as the main run would, and adjudicate against the mutated tree.
- **Pass: at least 18 of 20 injected defects have a candidate within ±3 lines that
  the adjudicator confirms.** The same threshold the readers met.
- Fail: the adjudicator prefix is revised and calibration re-run. The main run does
  not start on a failing adjudicator. Results written to `adjudication.md`.
- **Any change to the prefix re-runs calibration in full.** v1 scored 19/20 and was
  then revised (D-A9); the gate is the score of the prefix that actually runs, so v1
  is archived (`calib-v1-*`) and v2 is measured from scratch, need round included.

### 2. Main run

`adjudicate.py plan` builds the batches → `adjudication-plan.json`; the
parameterised runner dispatches them; `adjudicate.py ingest` validates replies into
`adjudicated.jsonl`. A reply that omits a candidate id, names an unknown id, or gives
a rejection without a code-citing reason is escalated whole — no verdict is ever
inferred for a candidate the adjudicator did not address.

Verdict row: `{id, verdict, reason, severity?, duplicate_of?, batch, pass}` where
`verdict ∈ confirmed|rejected|duplicate|stale|need`, `severity ∈ high|medium|low`
(confirmed only), `pass ∈ primary|second`.

### 3. Second opinions

Re-judged by an independent call, with candidates reshuffled into new batches so no
batch context is shared:

- every `confirmed` with severity `high`;
- a seeded 10% sample of `rejected`;
- a seeded 5% sample of `confirmed` medium/low.

Reported in `adjudication.md`: agreement rate per sample. **If more than 10% of
sampled rejections are overturned, the adjudicator is dropping real defects: halt,
revise the prefix, and re-adjudicate every rejection in the affected lenses.**

### 4. Promotion

`build_ledger.py` gains `load_adjudicated()`: each `confirmed` (or `disputed`)
candidate becomes a ledger row — id `M-<hash>`, `lens` = the reader lens,
`source: model:<lens>`, `confidence: adjudicated|disputed`, severity from the
adjudicator, `repro: static-only`, `blast_radius` from the graph, the adjudicator's
reason attached. Duplicates collapse onto their `duplicate_of` row's `also_flagged_by`.
The ledger stays regenerated from scratch; nothing is appended by hand.

## Amendments (recorded after the fact, 2026-10-31)

The work departed from this spec in three places. Each was a response to a
measurement, each is written up in `.remediation/adjudication.md`, and the spec should
have been amended when the decision was made rather than after:

1. **Clean-unit hole → full re-read, not lens revision.** The misses looked like
   reading noise, not a lens-definition gap, so all 571 remaining empty code/test pairs
   got a second independent read. 802 notes/historical pairs were not re-read: a known gap.
2. **Rejection overturn > 10% → every rejection re-judged, not prefix revision.**
   Rewording the prefix would have been a guess and voided calibration; a second
   verdict on all 2,475 rejections measures each one.
4. **One verdict row was removed by hand from the append-only `adjudicated.jsonl`.**
   `C-8d0741b1c0` carried a bookkeeping `unresolved` and then the judge's `confirmed`
   from a retry; the bug was fixed and the placeholder row deleted, asserted to be
   exactly that row. Earlier, calibration and primary rows written under since-fixed
   rules were removed the same way (`adjudication.md` lists each).
5. **Confirmations were second-judged above the stated 5%**: 225/1,360 medium and
   601/3,323 low, because re-planning after the primary set grew redrew the sample.
   More checking than specified, never less.
3. **Calibration has weak discriminating power** (random confirmer expected 17.8–18.5
   of 20). The 18/20 bar is kept as recorded but is not evidence of precision.

## Done looks like

- [x] `adjudication.md` reports adjudicator calibration ≥ 18/20 against the injected
      defects, with the per-defect table, from a run in this tree.
- [x] Every id in `candidates.jsonl` has exactly one primary terminal verdict in
      `adjudicated.jsonl`, or is listed in the adjudication escalation queue — a
      reconciliation script prints `unaccounted: 0`.
- [x] `escalated.jsonl`'s 21 `need` entries are each either answered (candidates
      ingested) or recorded as a repeated `need`.
- [x] Clean-unit sampling ran on ≥ 3 pairs per 50 units, its group results are in
      `adjudication.md`, and no two consecutive groups failed (or, if they did, the
      report says so and the ledger is marked incomplete).
- [x] Second-opinion agreement rates are in `adjudication.md`; the rejection-overturn
      rate is ≤ 10%, or the re-adjudication it triggers has been done.
- [x] `build_ledger.py` regenerates `ledger.jsonl` including model findings; its
      printed summary shows the adjudicated count, and that count equals confirmed +
      disputed in `adjudicated.jsonl`.
- [x] Tests (`tests/test_audit_adjudication.py`): ingest escalates a reply missing an
      id; escalates a rejection with no reason; is idempotent on re-run; the stale
      check marks a moved snippet stale and a present one not; `load_adjudicated`
      maps a verdict row to the ledger schema. Each test is shown red before green.
- [ ] `./scripts/verify.sh` passes on the final commit. *(checked at commit time, not here)*
- [x] `NEXT.md` updated: what adjudication found, and that Phase 2 (fixing) is next.

## Out of scope

- **Fixing anything.** That is Phase 2, and it consumes this ledger. No source file
  outside `.remediation/`, `specs/` and the test above is changed.
- `packages/website/**` — descoped by instruction, unchanged.
- ~~Re-reading units beyond the escalations and the clean-unit sample.~~ **Changed
  2026-10-16:** the resample found a hole, so all 571 remaining empty code/test pairs
  were re-read (see Amendments). Agent notes and historical docs remain out of scope.
- Executing repros. Every model finding is `repro: static-only`; Phase 2 confirms
  dynamically when it fixes.

## Verification

```
.venv/bin/python .remediation/scripts/adjudicate.py stats      # unaccounted: 0
.venv/bin/python .remediation/scripts/build_ledger.py          # adjudicated count
.venv/bin/python -m pytest tests/test_audit_adjudication.py -q
./scripts/verify.sh
```

## Notes / open questions

- Expected cost: ~650 primary batches + ~200 second-opinion batches + ~60
  calibration batches + ~55 phase-1 re-dispatches. At phase 1's observed rate of
  ~300 dispatches per limit window this is roughly three to four windows. Tokens are
  not a budget; the number is here so a stall is recognisable as one.
- If the adjudicator's batch output exceeds what one turn returns for 20 candidates,
  the batch cap drops to 10. Measured on calibration, not assumed.
