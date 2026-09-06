#!/usr/bin/env bash
# Run the full pipeline over the mutated tree: every touched unit x every lens.
#
# The agent never sees a packet or a reply -- the shell renders, dispatches and files
# them. That is not tidiness: at ~3k tokens a packet, routing 180 of them through an
# orchestrator's context costs more than the dispatches do, and routing 4,167 of them
# is impossible. The orchestrator's job is to start this and read the score.
#
# The loop survives a session limit. Dispatches that hit one leave no artifact, so
# each pass simply re-attempts whatever is still missing; when a whole pass makes no
# progress the limit is still in force and we wait before trying again. `caffeinate`
# keeps the host awake, because the first run lost dispatches to the Mac sleeping
# mid-response.
set -u

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
CAL_ROOT="${PI_CALIB_ROOT:-$HOME/.pi-calibration}"
OUTDIR="$REPO/.remediation/calibration-out"
PARALLEL="${PI_CALIB_PARALLEL:-4}"
WAIT_SECONDS="${PI_CALIB_WAIT:-900}"
MAX_PASSES="${PI_CALIB_PASSES:-40}"

cd "$REPO" || exit 1
mkdir -p "$OUTDIR"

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

log() { echo "$(date -Is) $*" >> "$OUTDIR/run.log"; }
count_done() { find "$OUTDIR" -name '*.json' ! -name '*.failed' | wc -l | tr -d ' '; }

log "calibration start: $TOTAL dispatches, parallelism $PARALLEL"

pass=0
while [ "$pass" -lt "$MAX_PASSES" ]; do
  pass=$((pass + 1))
  before=$(count_done)
  [ "$before" -ge "$TOTAL" ] && break

  log "pass $pass: $before/$TOTAL complete"
  caffeinate -i xargs -P "$PARALLEL" -L 1 "$REPO/.remediation/scripts/run_dispatch.sh" \
    < "$JOBS" >> "$OUTDIR/run.log" 2>&1

  after=$(count_done)
  if [ "$after" -ge "$TOTAL" ]; then
    break
  fi
  if [ "$after" -le "$before" ]; then
    # A whole pass with nothing gained means the limit is still in force. Waiting
    # is the only correct response; retrying immediately just burns the retry.
    log "pass $pass gained nothing ($after/$TOTAL) -- limit still in force, sleeping ${WAIT_SECONDS}s"
    sleep "$WAIT_SECONDS"
  else
    log "pass $pass: $after/$TOTAL complete"
  fi
done

FINAL=$(count_done)
log "calibration dispatches complete: $FINAL/$TOTAL after $pass passes"
echo "$FINAL/$TOTAL"
[ "$FINAL" -ge "$TOTAL" ]
