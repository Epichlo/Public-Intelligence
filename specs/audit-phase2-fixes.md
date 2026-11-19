# Spec: audit Phase 2 — fix what the ledger confirmed

## What this does

Works through `.remediation/ledger.jsonl`, starting with the 69 open high-severity
findings in shipped, non-document files, and either fixes each one or closes it with
evidence that it does not reproduce. Every model finding is `repro: static-only` and
the judge's precision was never independently measured (`adjudication.md`), so no
finding is fixed on its word alone.

## Method, per finding

1. **Reproduce first.** Write a test that fails because of the defect. If no such
   test can be written because the code already behaves correctly, the outcome is
   `not_reproduced`, with the passing test or command as evidence.
2. **Fix.** The smallest change that turns the test green. Paired modules
   (`CLAUDE.md`): check the twin and change both if both have the defect.
3. **Record** the outcome in `.remediation/fixes.jsonl`:
   `{id, outcome: fixed | not_reproduced | wont_fix, evidence}`. `build_ledger.py`
   applies these over the regenerated ledger; an unknown id is an error.
4. Batches of related findings share one commit. `./scripts/verify.sh` must pass on
   each commit.

`wont_fix` needs a reason a reviewer can check (for example, code cut from v1).

## Order

1. Auth and credential handling (security, fail-open paths)
2. Unbounded waits and resource leaks (timeouts, orphaned processes)
3. Deployment artefacts that cannot work (Dockerfile, systemd unit, CI)
4. Tests that cannot fail (test_integrity)
5. Remaining high, then medium in shipped code, then `disputed`, then `unresolved`

## Done looks like (for the high-severity tranche)

- [ ] Every one of the 69 open high findings in shipped non-document files has a
      `fixes.jsonl` outcome; `build_ledger.py` reports them applied. *(68 of 69;
      M-c6791e8e03 is in `.env.example`, which agents may not read -- needs a human.)*
- [x] Every `fixed` outcome names a test that was seen failing before the change
      (for strengthened tests: failing under a deliberate breakage of the behaviour).
- [x] Every `not_reproduced` names the command or test that shows correct behaviour.
- [ ] `./scripts/verify.sh` passes on the final commit.

## Gate addition: no tracked file is ignored (2026-11-19)

The hooks lint skips `.claude/worktrees/` because it is ignored, so a file
force-added there would be tracked yet unlinted. `scripts/verify.sh` step
`tracked ignored files` runs `scripts/check_tracked_ignored.py`, which asks the
trusted git from `state_fingerprint.py` for `ls-files -ci --exclude-standard` and
fails on any path, or if git cannot answer. Only stricter: it adds a failing case and
removes none.

- [x] `tests/test_no_tracked_file_is_ignored.py` runs the step's own line against a
      temp repo: red with a planted `git add -f .claude/worktrees/...` file, green
      without it, red on a directory git cannot read. All 3 failed before the step
      existed.

## Out of scope

- Findings in `experimental/` (cut from v1) beyond recording them `wont_fix` if touched.
- Docs and `.agents/` notes in this tranche.
- `packages/website/**` (descoped since phase 0).

## Verification

```
.venv/bin/python .remediation/scripts/build_ledger.py   # "phase-2 outcomes applied"
./scripts/verify.sh
```
