#!/usr/bin/env bash
# Phase 1: dispatch every pending (unit, lens) pair against the real tree.
#
# This is the calibration harness pointed at the repository instead of at a mutated
# copy -- deliberately the same machinery, because that is the machinery calibration
# measured. A run scored 20/20 with a different runner would be a measurement of
# something other than what ships.
#
# The agent never sees a packet or a reply. At ~3k tokens a packet, routing 4,167 of
# them through an orchestrator's context is not merely wasteful, it is impossible.
# The shell renders, dispatches and files; the orchestrator starts this and reads a
# count. That separation is why `runner.sh` -- which spends an Opus agent per unit to
# read NEXT.md and drive one dispatch -- is not used here.
#
# One pass. If it stops early, restart it: run_dispatch.sh skips any dispatch that
# already has a reply, so a restart costs only what is genuinely missing. Replies are
# ingested by phase1_ingest.py, which is what advances plan.json.
#
# PI_AUDIT_STAGE selects what is dispatched: `phase1` (default) for reader packets, or
# an adjudication pass -- `calib`, `primary`, `second` -- whose job list and reply
# directory come from adjudicate.py. One runner, so every stage inherits the breaker
# and the failure reporting that phase 1 paid to learn.
set -u

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
STAGE="${PI_AUDIT_STAGE:-phase1}"
# Which script owns a non-phase1 stage's job list and reply directory.
STAGE_SCRIPT="adjudicate.py"
[ "$STAGE" = "followup" ] && STAGE_SCRIPT="followup.py"
PARALLEL="${PI_AUDIT_PARALLEL:-4}"
if [ "$STAGE" = "phase1" ]; then
  OUTDIR="$REPO/.remediation/phase1-out"
else
  OUTDIR="$("$REPO/.venv/bin/python" "$REPO/.remediation/scripts/$STAGE_SCRIPT" outdir "$STAGE")" ||
    exit 2
fi

cd "$REPO" || exit 1
mkdir -p "$OUTDIR"

# A breaker tripped by a previous run must not stop this one before it starts.
rm -f "$OUTDIR/.halt" "$OUTDIR/.streak"

# Clear last pass's failures. A .failed from an earlier pass is not evidence about
# this one, and leaving them made the closing count a lie: the first report of
# "failures this pass: 4145" was the directory's whole history, most of it from a run
# two days earlier. run.log keeps the per-pass record, which is where history belongs.
find "$OUTDIR" -name '*.failed' -delete

JOBS="$(mktemp)"
trap 'rm -f "$JOBS"' EXIT

if [ "$STAGE" != "phase1" ]; then
  "$REPO/.venv/bin/python" "$REPO/.remediation/scripts/$STAGE_SCRIPT" jobs "$STAGE" > "$JOBS" ||
    exit 2
else
OUTDIR="$OUTDIR" "$REPO/.venv/bin/python" - > "$JOBS" <<'PY'
import json
import os
import pathlib

plan = json.loads(pathlib.Path(".remediation/plan.json").read_text(encoding="utf-8"))
outdir = os.environ["OUTDIR"]
for unit in plan["units"]:
    for lens in unit["lenses_pending"]:
        print(unit["id"], lens, outdir)
PY
fi

TOTAL=$(wc -l < "$JOBS" | tr -d ' ')
if [ "$TOTAL" -eq 0 ]; then
  echo "0/0 -- nothing pending"
  exit 0
fi

# BSD date has no -Is. The calibration runner used it and logged an error on every
# line for the whole run; the timestamps it was supposed to write never existed.
stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

echo "$(stamp) $STAGE start: $TOTAL dispatches, parallelism $PARALLEL" >> "$OUTDIR/run.log"

caffeinate -i xargs -P "$PARALLEL" -L 1 "$REPO/.remediation/scripts/run_dispatch.sh" \
  < "$JOBS" >> "$OUTDIR/run.log" 2>&1

DONE=$(find "$OUTDIR" -name '*.json' ! -name '*.failed' | wc -l | tr -d ' ')
FAILED=$(find "$OUTDIR" -name '*.failed' | wc -l | tr -d ' ')
echo "$(stamp) $STAGE replies: $DONE, failures this pass: $FAILED" >> "$OUTDIR/run.log"

# A stopped run is not a finished one, and the difference has to survive being read
# quickly. The calibration scorer refuses to grade a partial run for the same reason:
# a rate limiter's verdict must never be presentable as the pipeline's.
if [ -e "$OUTDIR/.halt" ]; then
  echo "$(stamp) HALTED on consecutive failures" >> "$OUTDIR/run.log"
  echo "HALTED: the run stopped on consecutive failures -- $DONE replies on disk."
  echo "This is NOT a completed pass."
  # A HALT MUST NAME ITS OWN CAUSE. "Inspect a .failed file" is how a SIGKILLed,
  # quarantined binary spent nine hours being reported as a rate limit: the summary
  # said only THAT dispatches failed, and a guess supplied the why. The cause is
  # already written in those files, so print it rather than describe where it lives.
  echo "Why they failed:"
  "$REPO/.venv/bin/python" "$REPO/.remediation/scripts/summarize_failures.py" "$OUTDIR"
  echo "Re-run to resume; dispatches that already have a reply are never redone."
  exit 75
fi

echo "$DONE replies on disk; $TOTAL were pending at start"
