# NEXT

## State

**Audit phases 0, 1 and adjudication are complete (2026-10-31). Phase 2 — fixing —
is under way (spec: `specs/audit-phase2-fixes.md`).**

Phase 2 progress, 2026-11-03: of the 69 open HIGH findings in shipped non-document
files, 68 have an outcome in `fixes.jsonl` -- 58 fixed (each with a test seen
failing first), 5 not reproduced, 5 won't fix (with reasons; mostly the unbuilt
split-inference path). One is open and needs a human: M-c6791e8e03 is in
`packages/scheduler/.env.example`, which agent sessions are not permitted to read.

Medium tranche, security first (2026-11-03, later session): `fixes.jsonl` now holds
119 outcomes, 29 of them new in 22fbaeb..1237de5 (16 fixed, 11 wont_fix, 2
not_reproduced; counted with `git diff 22fbaeb..1237de5 -- .remediation/fixes.jsonl`,
correcting a session report that said 36 / 21 / 13). Batches done, one commit each, gated: node-id key-expression injection;
request size bounds; SQLite file mode (node tokens stay recoverable -- the Scheduler
presents them -- `wont_fix`); JWT `iss`/`aud` (tokens minted before this must be
re-issued, see docs/OPERATING.md); canary release-on-one-pass and first-model-only
probing; split-inference dead code `wont_fix`; Docker sandbox hardening.

Measured after those batches (model findings, shipped non-document files): open high
1 (M-c6791e8e03, needs a human), open medium 696, of which 98 are `security`. In
`packages/*/src` specifically: 19 open medium security model findings plus 11 bandit
rows (B404/B603/B607/B605/B311, low-signal subprocess notes). Next, the 19:

- Fleet-token-only reads with no caller identity: M-642ca0b9d6 (telemetry),
  M-e46b9782dd + M-b410ca7d39 (usage per node), M-9522e4072b (canary summary),
  M-414fefde62 (/status inventory). One batch; needs an identity design call (D10).
- Mesh replies unauthenticated / unbound to the request: M-3afdc606b9, M-365255e071,
  M-4d69734489, M-8e03a8befd. One batch; it is a protocol change in `pi_shared`.
- Node self-reported identity/address: M-05a7f138c8, M-48d5958547, M-5157b94003,
  M-8493d0b047, M-99c399aa67.
- Singles: M-70bfa11d56 (node accepts plain-http scheduler_url), M-7e5cb7210c
  (liveliness DELETE evicts), M-8e5f72a6ee (credit scales with node-controlled
  duration), M-a1137a5cf7 (open admission with no invite -- D4 says deliberate,
  likely `wont_fix` with that citation), M-d27c3d531d (.env loading keyed on pytest).

Then the remaining open medium in shipped code, then `disputed`.

- Phase 1: all 4,167 dispatches read; escalations answered; clean-unit resampling
  found a hole, answered by re-reading all 571 empty code/test pairs. 802 empty pairs
  over agent notes / historical docs were NOT re-read: a recorded known gap.
- Adjudication: judge calibrated 20/20; every candidate has a terminal verdict;
  every rejection was re-judged by a second judge. Full record: `adjudication.md`,
  design: `specs/audit-adjudication.md`.
- `ledger.jsonl`: 6,643 rows (920 tool, 6 observed, 5,717 adjudicated). Model rows:
  open 4,799 · disputed 424 · unresolved 494.

## Next: Phase 2 — fix

Work from `ledger.jsonl`, never from candidates. Suggested order:

1. `state: open`, `severity: high`, in shipped non-document files (not
   `experimental/`, not `.md`, not `.agents/`): 69 rows, code and tests together.
2. Open medium in shipped code (744).
3. `disputed` (424): two judges disagreed; a human or a repro decides.
4. `unresolved` (494): the judge could not decide from what it was shown; settle by
   running the code.
5. `experimental/` and docs/notes last; experimental is cut from v1 (CLAUDE.md).

Every model finding is `repro: static-only`: confirm it dynamically when fixing, and
a finding that does not reproduce is closed with that evidence, not silently.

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
