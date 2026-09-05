# NEXT

## Do exactly this
Run `.venv/bin/python .remediation/scripts/dispatch.py next` — it names one unit and
one bundle. Render its packet with `dispatch.py packet <unit> <bundle>` and dispatch
that text, verbatim and unaltered, to ONE Haiku 4.5 subagent. Max 3 turns.
Append the worker's JSON candidates to `.remediation/candidates.jsonl`, one object
per line, each with `unit_id`, `bundle` and `path` added. Do not adjudicate yet.
If the worker returns `{"need":"<path>"}`, append that file's text to the packet and
re-dispatch once; if it asks again, write the unit to `.remediation/escalated.jsonl`
and move on.

## Then
1. `.venv/bin/python .remediation/scripts/dispatch.py done <unit> <bundle>`
2. `git add -A && git commit -q -m "audit <unit> bundle <bundle>"`
3. Rewrite this file with the next unit's id and bundle. Exit.

## Standing facts (do not re-derive)
- Packets: `.remediation/packets/`. Pass them BYTE-FOR-BYTE. Never edit the prefix —
  a varying prefix costs every prompt-cache hit in a 1,793-dispatch run.
- Workers never explore. No file reads, no grep, no commands. One slice only.
- Adjudicate when `candidates.jsonl` reaches 20, in batches of 20, with Opus. Feed
  each candidate its claim, its snippet and ±10 lines — never a file, never the repo.
  Promote to `ledger.jsonl`; keep rejections with a one-line reason, they are
  calibration data. Do not deduplicate across bundles.
- `ledger.jsonl` already holds 920 Tier 0 rows. Never open it; query it by script.
- CALIBRATION IS DUE AFTER UNIT 20 AND HAS NOT RUN. Inject 20 synthetic defects
  across all nine classes into a scratch worktree, record them in
  `calibration-key.json`, run the pipeline over the mutation without re-reading the
  key, and report catch rate in `calibration.md`. Below 16/20, improve the worked
  examples for the missed classes and re-run. Do not proceed on a failed calibration
  and do not adjust the threshold.
- Then every 50 units, Opus re-audits 3 units Haiku returned clean. Two consecutive
  clean-audit failures means the net has a hole: stop and revise the examples.
- Phase 1 is READ-ONLY against the repo. The only writes are under `.remediation/`
  and the scratch calibration worktree.
- `packages/website/**` is descoped by instruction and is not in `plan.json`.
- Do not read any file not named here. Do not read `plan.json`, `ledger.jsonl`,
  `graph.json`, `inventory.jsonl`, `run.log`, or the master plan. `dispatch.py`
  reads them for you.

## State
Cursor 0 of 703 units. 1,793 dispatches planned, 1 done. 69,933-line contract.
candidates.jsonl holds 1. HALTED PENDING A COST DECISION -- see cost-measurement.md;
one dispatch measured 24,997 tokens against a 1,300-token packet.
Next: U-0001, bundle C.
