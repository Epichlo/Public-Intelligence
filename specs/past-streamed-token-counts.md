# Spec: past streamed token counts are marked as overstated, not rewritten

## What this does

Before `dbce566` (2026-11-13), a completion streamed over the mesh was metered by
the length of Ollama's JSON frames rather than of the text in them, so its
`completion_tokens` was several times too high. New records are right. This
settles what happens to the old ones: they are left as recorded, the operator is
told how to recognise the period, and a test holds the fact that makes leaving
them safe, which is that credits never depended on them.

## Done looks like

- [ ] A test shows a host's credit for a request is the same whatever
      `completion_tokens` the request recorded —
      `packages/scheduler/tests/test_credits_do_not_depend_on_token_counts.py`.
- [ ] `docs/OPERATING.md` says which records are affected (streamed, over the
      mesh, recorded by a Scheduler older than `dbce566`), that the stored rows
      are not corrected and why, that credits and balances are unaffected, and
      that every figure the API and dashboard show is over the most recent 500
      requests, so the overstated rows leave those figures as new requests arrive.
- [ ] ROADMAP and the plan say "marked, not corrected".

## Out of scope

- **Correcting the rows.** `usage_records` has no column saying whether a request
  was streamed or which transport carried it, so the affected rows cannot be told
  from the unaffected ones, and the inflation factor varies with the model's
  frame size. Any rewrite would be a guess applied to rows that may have been
  right. An append-only metering table that a later version edits on a guess is
  worse than one with a documented bad period.
- A per-database marker (a "token counts are exact from" timestamp in
  `schema_meta`, shown by `/usage` and the panel). It would let the dashboard
  label the period instead of the operator reading a document. Not built: nothing
  shows more than the last 500 requests, so the label would disappear on its own.
  Listed in the plan. **Built 2026-11-16**: specs/token-count-marker.md.
- Existing credit balances. Not touched; nothing about them was wrong.

## Verification

```
(cd packages/scheduler && ../../.venv/bin/python -m pytest tests/test_credits_do_not_depend_on_token_counts.py -q)
./scripts/verify.sh
```

## Notes / open questions

- Only the mesh path was affected. The HTTP path always unwrapped frames, and
  non-streamed requests were counted from the returned text.
