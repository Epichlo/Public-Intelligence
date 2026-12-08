# Spec: the strict citation checker checks each row at the commit that wrote it

## What this does

`.remediation/scripts/recheck_model_citations.py` checked every strict fixes.jsonl
row (line >= STRICT_FROM_LINE) against the working tree. A later commit that moves
code made a correct old row fail, and appending a re-cite could not fix it; skipping
superseded rows instead would let a later row hide an earlier wrong citation. Now
each strict row is checked against the commit that appended its line (`git blame`
on fixes.jsonl), and the latest row per id is also checked against the working tree.

## Done looks like

- [x] A row right when written, whose code later moved, passes once a re-cite is
      appended (test_appending_a_re_cite_fixes_a_line_that_moved; red on the old
      checker).
- [x] A row wrong when written fails even if the code later moved under it and a
      correct row was appended (test_a_later_row_cannot_hide_an_earlier_wrong_citation;
      red on the old checker).
- [x] The latest row per id is still checked at the working tree
      (test_the_latest_row_is_also_checked_at_the_working_tree).
- [x] Uncommitted rows are checked at the working tree; with no fixes.jsonl history
      every strict row is, and the summary line says which mode ran.
- [x] On the real ledger: 0 mismatches.

## Out of scope

- Non-strict (pre-STRICT_FROM_LINE) rows and ledger model rows: unchanged, checked
  at the working tree.

## Verification

```
.venv/bin/python -m pytest tests/test_audit_recheck_model_citations.py -q
.venv/bin/python .remediation/scripts/recheck_model_citations.py
```
