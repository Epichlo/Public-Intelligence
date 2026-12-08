# Spec: the gate runs the suites under python3.11 and python3.12

## What this does

`scripts/verify.sh` byte-compiled the shipped sources under the other CI
interpreters and ran the test suites only under the venv's (3.14). 889336e put a
runtime `cast(...memoryview[int]...)` in a node test; it compiles everywhere and
raises `TypeError` when run before 3.14, so CI's 3.11/3.12 legs failed two node
tests while the local gate said PASS. The gate now runs the node, scheduler and
root suites under each older interpreter it finds, in a cached throwaway venv.

## Done looks like

- [x] The cast is quoted; `packages/node/tests` passes under a real python3.11.
- [x] No other runtime-evaluated 3.12+/3.14-only typing in src or tests (grep for
      subscripted `memoryview`, PEP 695 `type`/generic syntax, newer typing names).
- [x] `scripts/compat_venv.sh PYTHON` builds `.venv/compat/<PYTHON>` (gitignored),
      rebuilt only when the interpreter version or a pyproject.toml changes; a
      failed build fails the step.
- [x] For 3.11 and 3.12 (unless it is the gate's own interpreter): steps
      `venv under`, `pytest (node) under`, `pytest (scheduler) under`,
      `pytest (root e2e) under` (the last skipped and recorded under `--quick`).
- [x] Not installed -> `suites under pythonX (not installed)` in `skipped`, no step.
      On GitHub Actions -> `suites under pythonX (CI matrix leg)` in `skipped`.
- [x] `tests/test_gate_runs_suites_under_older_pythons.py` covers each of the
      above, and plants the exact cast to show the 3.11 step goes red under a real
      python3.11 (and green with the cast quoted).

## Out of scope

- 3.14 suites when the gate's venv is older (CI's 3.14 leg covers it).
- Windows local gate runs of these steps (venv path is POSIX; CI skips them).

## Verification

```
./scripts/verify.sh
.venv/bin/python -m pytest tests/test_gate_runs_suites_under_older_pythons.py -q
```

## Notes

- Cost: ~20s per venv build (once), ~25s for node+scheduler and ~4.5 min for the
  root suite per interpreter on a full run.
