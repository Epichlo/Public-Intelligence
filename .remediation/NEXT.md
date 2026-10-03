# NEXT

## State

Phase 0 complete. **Phase 1 dispatch complete 2026-10-03**: all 4,167 dispatches
answered and ingested, all 560 units and 69,933 contract lines read. 11,665
candidates in `candidates.jsonl`, none adjudicated. 21 escalations queued, every one
the `need` form (a reader asking for a neighbouring file), none malformed.
Next is "Still to do" below, starting with adjudication.

- Inventory: 653 files. Tier-0 (tool-derived) findings in `ledger.jsonl`: 920 rows.
- Read contract: 69,933 lines across **560 units**, 552 of them whole files.
- **Calibration: PASS — 20/20 against a threshold of 18**, scored 2026-09-20.
  See `calibration.md`, including the chance baseline that makes the number mean
  something. Phase 1 was gated on this and is now unblocked.
- Phase 1 dispatches: 4,167 planned, 4,167 done. `dispatch.py stats` confirms.

## How phase 1 runs

The shell renders, dispatches and files. **No packet or reply passes through an
orchestrator's context** — at ~3k tokens a packet, 4,167 of them cannot. The
orchestrator starts a run and reads a count.

```bash
.remediation/scripts/phase1_run.sh          # dispatch every pending (unit, lens)
.venv/bin/python .remediation/scripts/phase1_ingest.py   # replies -> candidates.jsonl
```

`PI_AUDIT_PARALLEL` sets concurrency (default 4). Both steps are **restartable and
idempotent**: a dispatch with a reply on disk is never redone, and a reply whose lens
is no longer pending is never recorded twice. If a run stops early — a session limit
is the usual reason — just run it again; it costs only what is genuinely missing.

`runner.sh` is the **previous** design: one Opus agent per unit, driven by this file,
committing as it goes. It is superseded by the two commands above and should not be
used. It predates the 2026-09-05 redesign and still assumes A/B/C bundles.

## Standing facts (do not re-derive)

- Packets: `.remediation/packets/`, prefix + one lens block, concatenated by
  `dispatch.py`. Never hand-copy the prefix — a varying prefix costs every
  prompt-cache hit in the run.
- Readers never explore. `--allowed-tools ""`, one file, one lens, `--max-turns 1`.
- Readers run from a neutral temp directory, because `claude -p` inside the repo
  inherits `.claude/settings.json`, the hooks and `CLAUDE.md`, and answers with prose
  about a stale gate bundle instead of JSON.
- Phase 1 is **read-only** against the repo. The only writes are under
  `.remediation/`.
- `packages/website/**` is descoped by instruction and is not in `plan.json`.
- `ledger.jsonl` is regenerated from scratch by `build_ledger.py`. Never append to it
  directly; findings that no analyser produced go in `observed.jsonl`.
- Do not read `plan.json`, `ledger.jsonl`, `graph.json` or `inventory.jsonl` into
  context. The scripts read them for you.

## Still to do

1. **Adjudication has not started.** Candidates land in `candidates.jsonl`
   unadjudicated. Promote to `ledger.jsonl` in batches of 20, with Opus, feeding each
   candidate its claim, its snippet and ±10 lines — never a file, never the repo.
   Keep rejections with a one-line reason; they are calibration data.
2. **Clean-audit sampling.** Every 50 units, re-audit 3 units that came back clean.
   Two consecutive clean-audit failures means the net has a hole: stop and revise the
   lens examples.
3. **`escalated.jsonl` is a work queue**, not an archive. A malformed reply consumes
   its lens so the run cannot loop on it forever; re-dispatching those units is a
   deliberate later pass.
