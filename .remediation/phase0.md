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
