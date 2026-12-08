# Spec: each database says from when its token counts are exact

## What this does

A Scheduler older than `dbce566` (2026-11-13) overstated `completion_tokens` for
completions streamed over the mesh, and the old rows are not corrected
(specs/past-streamed-token-counts.md). An operator could only learn that from
`docs/OPERATING.md`. Each database now records the moment a Scheduler that counts
correctly first opened it, the usage reads report that moment and how many of the
requests they cover are older than it, and the host's dashboard panel says so next
to the token figure when any are.

## Done looks like

- [x] Opening a database that has no `token_counts_exact_from` row in `schema_meta`
      writes one, holding the current Unix time. Opening it again leaves the value
      alone — `packages/scheduler/tests/test_token_count_marker.py`.
- [x] A database that is new (no usage rows when the marker is written) has every
      later record at or after the marker, so nothing is ever labelled — same file.
- [x] `GET /usage`, `GET /nodes/{id}/usage`, `GET /nodes/{id}/contribution` and
      `GET /metrics` each carry `token_counts_exact_from` (a number, or `null`
      when the Scheduler runs without a database) and a count of the requests in
      their window recorded before it (`requests_before_exact_token_counts`) —
      same file, through the real routes with a real `SQLiteStore`.
- [x] No stored usage row is changed by any of this — same file.
- [x] The host's panel shows a note naming how many of the listed window's
      requests predate the marker, only when that number is above zero, and the
      note says credits are unaffected —
      `packages/website/src/components/contribution-view.test.tsx`.
- [x] A reply without the two fields (an older Scheduler) still parses and shows
      no note — `packages/website/src/components/contribution-summary.test.ts`.
- [x] `docs/OPERATING.md` names the fields.

## Out of scope

- **Correcting any row.** Unchanged from the earlier spec: affected rows cannot be
  told from unaffected ones.
- **Saying which rows are wrong.** The marker says "recorded before this
  Scheduler could count streamed mesh replies exactly". A row older than it may
  be a non-streamed or HTTP request, which was always right.
- **The true date of the fix for a database that was already upgraded.** A
  database first opened by a fixed Scheduler between 2026-11-13 and this change
  gets its marker when *this* version first opens it, so some correct rows are
  labelled as possibly overstated. The label errs towards warning. Not solved.
- The `/status` page. It shows fleet figures from `/metrics`; the field is in the
  response, and no label is rendered there.
- A schema version bump. The key is a new row in an existing key/value table.

## Verification

```
(cd packages/scheduler && ../../.venv/bin/python -m pytest tests/test_token_count_marker.py -q)
npm --prefix packages/website test
./scripts/verify.sh
```

## Notes / open questions

- The label disappears on its own once 500 newer requests exist, because every
  figure is over the most recent 500. That was the reason not to build this; it
  is built because the operator who reads the dashboard in the meantime is the
  one who needs it.
