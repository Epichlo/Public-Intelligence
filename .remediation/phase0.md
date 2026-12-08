# Phase 0 — Freeze and inventory (COMPLETE)

## 1. Baseline

```
$ git tag -f remediation/baseline HEAD
$ git rev-parse --short remediation/baseline
677bc94
```

Every later diff is measured against this tag. The tree at tag time was clean of
tracked modifications; the only untracked path was `website-PublicIntelligence/`,
addressed in `exclusions.md`.

## 2. Inventory

`.remediation/inventory.jsonl` — 653 records, one per tracked file. Fields: `path`,
`language`, `loc`, `bytes`, `sha256`, `binary`, `last_commit`, `last_commit_date`,
`is_test`, `test_covered`, `test_covered_basis`, `dependencies`, `dependents`,
`read_contract`.

**On `test_covered`.** Derived statically: a file is covered if it is itself a test,
or if any test file reaches it through the import edges in `graph.json`. The repo has
a `.coverage` database but it is stale and holds 47 of 653 files; trusting it would
have reported the scheduler core as tested and most of the repo as not, both wrong.

Result: **224 of 653** files covered.

## 3. Dependency graph

`.remediation/graph.json` — `nodes`, `edges`, `reverse_edges`, `external_imports`.
570 first-party edges. Python resolved by `ast` against a first-party module index;
TypeScript by `@/`-alias and relative-specifier resolution against the real file set.
Third-party imports are kept in `external_imports` rather than dropped, because
version skew is a Phase 1 lens.

## 4. The read contract

**77,928 lines across 647 files.**

Every tracked line except the 23,515 in the 6 files enumerated in `exclusions.md`,
each machine-written build output or a vendored lockfile, each audited by a named
tool instead.

## Exit artifacts

- `.remediation/inventory.jsonl` ✅
- `.remediation/graph.json` ✅
- `.remediation/exclusions.md` ✅

---

## 5. Tier 0 sweep (step 4) — COMPLETE

Nine analysers run before a single model token was spent. Full detail, including the
four checks that could **not** run and are therefore `UNVERIFIED` rather than clean,
is in `tools.md`. Raw output is kept verbatim in `raw/`.

**920 ledger rows.** high 154 / medium 510 / low 256.

Two scoping corrections are recorded there rather than quietly fixed: the first
bandit run walked untracked `.kilo/` and returned 32,615 results, so every tool was
re-run against an explicit file list built from `inventory.jsonl`; and a prefix table
misfiled all 191 `SLF001` findings as high-severity security, which is why the high
count is 154 and not 345.

## 6. Read plan (step 5) — COMPLETE

`plan.json` — **703 units, 1,793 dispatches, 69,933 lines.** Covered lines reconcile
exactly against the in-scope contract; no unit exceeds the 200-line cap.

- Units are cut at structural boundaries (`ast` top-level nodes for Python, ATX
  headings for markdown) and **balanced**, not greedy. Greedy cutting left a runt
  tail in 361 of 439 multi-unit files: 466 units of <=20 lines, 42% of the plan
  covering 6% of the contract, each still costing a full set of dispatches. Balanced
  segmentation lands on 703 units, which is the theoretical minimum.
- Prose runs bundles A and C, not B. Markdown is 309 of the 703 units; bundle B is
  state, concurrency and failure, and a markdown file has no runtime for any of them.
  Recorded per-unit in `bundles_planned` as a plan decision made before the run, so
  no unit is ever marked read by a bundle that was not run over it.

`packages/website/**` is descoped by instruction — 84 files, 7,995 lines. The Phase 0
whole-tree measurement of 77,928 lines is unchanged and is retained in `plan.json` as
`phase0_contract_lines`, so the halt check compares like with like.

## Exit artifacts

- `inventory.jsonl` `graph.json` `exclusions.md` — steps 1-3 ✅
- `ledger.jsonl` (920 rows) `tools.md` `raw/` — step 4 ✅
- `plan.json` (703 units) — step 5 ✅
- `packets/` `scripts/dispatch.py` `runner.sh` `NEXT.md` — Phase 1 machinery ✅

**Phase 1 has not started.** 0 of 1,793 dispatches run. Calibration is due after
unit 20 and has not run.
