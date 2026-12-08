# Phase 0 step 4 — the Tier 0 sweep

Every deterministic analyser available for the languages in the tree, run before a
single model token was spent. Raw output is kept verbatim in `.remediation/raw/`;
`.remediation/scripts/build_ledger.py` normalises it into `ledger.jsonl`.

Baseline: `remediation/baseline` = `677bc94`. Scope: the 647 read-contract files from
`inventory.jsonl` (Python subset: 235 files; TS/JS subset: 70).

## What ran

| Tool | Version basis | Scope | Raw | Result |
|---|---|---|---|---|
| ruff | project `.venv` | 235 py files | `ruff-extended.json` | 4,107 findings |
| bandit | project `.venv` | 235 py files | `bandit.json` | 2,299 findings |
| mypy `--strict` | project `.venv` | 3 pkg `src/` + `tests/` + `scripts/` | `mypy-strict.txt` | 38 errors |
| vulture `--min-confidence 60` | scratch venv | 235 py files | `vulture.txt` | 201 findings |
| detect-secrets | scratch venv | all 647 files | `detect-secrets.json` | 5 hits |
| pip-audit | scratch venv | project venv + env | `pip-audit*.json` | **clean** |
| tsc `--noEmit` | `packages/website/node_modules` | website tsconfig | `tsc.txt` | **clean** |
| eslint | `packages/website/node_modules` | 72 website files | `eslint.json` | **clean** |
| npm audit | `packages/website` | dependency tree | `npm-audit.json` | 13 (10 high, 3 moderate) |

### On the ruff invocation

The gate already selects `E,W,F,I,N,UP,B,A,C4,RET,SIM,ARG,RUF` and `PLW1514`, so
running those again would find nothing — the tree is clean under them by definition.
The sweep therefore selects the *complement*: 23 defect-shaped rule families the gate
does not enforce.

    ASYNC,S,BLE,DTZ,EXE,G,INP,LOG,PIE,PT,PERF,PL,RSE,SLF,T20,TID,TRY,YTT,FURB,ERA,FBT,PTH,TC

`--isolated` is deliberate: with the project config loaded, per-file-ignores written
for the gate's rule set would have suppressed sweep findings too.

### Two scoping corrections worth recording

**`.kilo/` is untracked and was walked on the first attempt.** Bandit returned 32,615
results, 30,313 of them from `.kilo/`, which `git ls-files` does not list and which is
consequently absent from `inventory.jsonl`. Every tool was re-run against an explicit
file list built from the inventory. A tool pointed at a directory rather than a file
list audits whatever happens to be on that disk, which is not the same thing as
auditing the repository.

**`packages/website/` is descoped by instruction** (see the `exclusions.md` addendum).
Its tool findings are still loaded — `tsc`, `eslint` and `pip-audit` found nothing, and
the 13 `npm audit` advisories are recorded with `state: deferred` rather than dropped,
so they are not mistaken for open work but are also not lost.

## What could not run, and why

| Tool | Why not | What is consequently unaudited |
|---|---|---|
| **semgrep** | not installed; not available offline | Cross-function taint paths. Nothing else in the sweep follows a value from an untrusted source to a sink — ruff `S` and bandit are both single-expression matchers. This is the largest gap. |
| **gitleaks** | not installed | Git *history*. `detect-secrets` scans the working tree only, so a credential committed and later removed is invisible to this sweep. |
| **coverage** | the repo's `.coverage` is stale (47 of 653 files) and was not regenerated | Real per-line coverage. `test_covered` in the inventory is a static import-reachability approximation, documented in `phase0.md`. |
| **eslint type-aware rules** | website config is Next's default set | TS findings beyond syntax. A clean eslint result here is weak evidence, not strong — the config has no `@typescript-eslint` type-checked rules enabled. |

A check that could not run is `UNVERIFIED`, never `PASS`. The four rows above are
gaps in this sweep's coverage, not clean results.

## The defect/noise split

Loading all 4,107 ruff findings individually would make Phase 2's partitioning
meaningless: 2,176 are `S101` (assert used), which in a test file is the point of the
file rather than a defect. Codes are therefore sorted into two sets.

- **Promoted** — one ledger entry each, with a concrete `consequence`.
- **Aggregated** — one entry per code, carrying `member_count` and the full member
  list in `members`, so the finding is recorded and countable without drowning the
  partition.

Nothing is dropped. An aggregate is still a ledger entry; it has a count instead of a
line number.

The one genuine exclusion is 33 vulture hits on `exc_type` / `exc_val` / `exc_tb` —
the `__exit__` protocol requires those parameters and they cannot be removed. That is
a known false positive of the tool, recorded here rather than filed 33 times.

### A misclassification caught on the first build

The prefix table matched in list order, so `SLF001` (private member access, 191
findings) matched the bare `S` security prefix before reaching `SLF`. All 191 were
filed as high-severity security findings, which moved the high-severity count from
154 to 345. Matching is now longest-prefix-first. A prefix table where one key is a
prefix of another has to be ordered by specificity or it will do this again.

## Result

    ruff            promoted=525   aggregated=3582
    bandit          promoted=123   aggregated=2176
    mypy --strict   promoted=38
    vulture         promoted=168   known-FP dropped=33
    detect-secrets  promoted=5     (confidence=candidate)
    npm audit       promoted=13    (state=deferred, website descoped)

    ledger rows: 920

    by severity: {'high': 154, 'low': 256, 'medium': 510}
    by class:    {'concurrency': 16, 'config': 81, 'contract': 229,
                  'correctness': 6, 'dead': 174, 'failure': 132,
                  'security': 247, 'test_integrity': 35}

`detect-secrets` hits carry `confidence: candidate`, not `certain`: entropy and
keyword detectors fire on test fixtures, and adjudication is exactly what that field
is for. Two of the five share a hashed secret — `VERIFY.md:213` and
`packages/scheduler/tests/test_credential_issuance.py:212` — meaning the same key
material appears in both source and documentation.
