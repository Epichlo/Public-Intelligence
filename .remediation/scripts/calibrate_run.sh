#!/usr/bin/env bash
# Run the pipeline over the mutated tree: every touched unit x every lens.
#
# The agent never sees a packet or a reply -- the shell renders, dispatches and files
# them. That is not tidiness: at ~3k tokens a packet, routing 180 of them through an
# orchestrator's context costs more than the dispatches do, and routing 4,167 of them
# is impossible. The orchestrator's job is to start this and read the score.
#
# One pass. Build the job list, run it, report how many completed, exit. If it stops
# early, restart it -- run_dispatch.sh skips dispatches that already have a reply, so
# a restart costs only what is genuinely missing.
#
# `caffeinate -i` keeps the host awake for the duration: dispatches were lost on the
# first run to the Mac sleeping mid-response.
set -u

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
CAL_ROOT="${PI_CALIB_ROOT:-$HOME/.pi-calibration}"
OUTDIR="$REPO/.remediation/calibration-out"
PARALLEL="${PI_CALIB_PARALLEL:-4}"

cd "$REPO" || exit 1
mkdir -p "$OUTDIR"

# run_dispatch.sh's circuit breaker is shared; a trip left by an earlier run would
# otherwise make this one exit without dispatching anything.
rm -f "$OUTDIR/.halt" "$OUTDIR/.streak"

UNITS=$("$REPO/.venv/bin/python" -c "
import json, pathlib
key = json.loads(pathlib.Path('.remediation/calibration-key.json').read_text(encoding='utf-8'))
print('\n'.join(sorted({d['unit_id'] for d in key['defects']})))
")
LENSES=$("$REPO/.venv/bin/python" -c "
import json, pathlib
plan = json.loads(pathlib.Path('.remediation/plan.json').read_text(encoding='utf-8'))
print('\n'.join(plan['lenses']))
")

JOBS="$(mktemp)"
trap 'rm -f "$JOBS"' EXIT
for u in $UNITS; do
  for l in $LENSES; do
    printf '%s %s %s %s\n' "$u" "$l" "$OUTDIR" "$CAL_ROOT"
  done
done > "$JOBS"
TOTAL=$(wc -l < "$JOBS" | tr -d ' ')

echo "$(date -Is) calibration start: $TOTAL dispatches, parallelism $PARALLEL" >> "$OUTDIR/run.log"

caffeinate -i xargs -P "$PARALLEL" -L 1 "$REPO/.remediation/scripts/run_dispatch.sh" \
  < "$JOBS" >> "$OUTDIR/run.log" 2>&1

DONE=$(find "$OUTDIR" -name '*.json' ! -name '*.failed' | wc -l | tr -d ' ')
echo "$(date -Is) calibration dispatches complete: $DONE/$TOTAL" >> "$OUTDIR/run.log"
echo "$DONE/$TOTAL"
[ "$DONE" -ge "$TOTAL" ]
