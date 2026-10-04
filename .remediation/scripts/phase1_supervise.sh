#!/usr/bin/env bash
# Restart phase-1 passes until every planned dispatch has a reply.
#
# phase1_run.sh's header already tells a human what to do when a pass stops early:
# run it again, because completed dispatches are never redone. This does that on a
# fixed interval. It is NOT the retry machinery that was removed in e1d5d1c -- it
# does not inspect a failure, classify it, or decide whether it was retryable. It
# restarts a stopped pass on a clock, and the clock does not care why it stopped.
#
# IT DELIBERATELY DOES NOT INGEST OR COMMIT. Dispatch writes only into the gitignored
# reply directory, so the working tree stays clean and the gate receipt stays valid
# for however many hours this grinds. Ingestion moves tracked state (plan.json,
# candidates.jsonl) and stays a foreground step run by someone who is watching.
#
#   .remediation/scripts/phase1_supervise.sh
#
# PI_AUDIT_RETRY_INTERVAL  seconds between passes (default 1800)
# PI_AUDIT_MAX_PASSES      give up after this many passes (default 60)
set -u

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
STAGE="${PI_AUDIT_STAGE:-phase1}"
# Which script owns a non-phase1 stage's job list and reply directory.
STAGE_SCRIPT="adjudicate.py"
[ "$STAGE" = "followup" ] && STAGE_SCRIPT="followup.py"
export PI_AUDIT_STAGE="$STAGE"
if [ "$STAGE" = "phase1" ]; then
  OUTDIR="$REPO/.remediation/phase1-out"
else
  OUTDIR="$("$REPO/.venv/bin/python" "$REPO/.remediation/scripts/$STAGE_SCRIPT" outdir "$STAGE")" ||
    exit 2
fi
INTERVAL="${PI_AUDIT_RETRY_INTERVAL:-1800}"
MAX_PASSES="${PI_AUDIT_MAX_PASSES:-60}"

cd "$REPO" || exit 1
stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# Pairs that the plan still wants and that have no reply on disk. plan.json is only
# advanced by ingestion, so a pair already answered but not yet ingested must not be
# counted as outstanding -- otherwise this never terminates.
outstanding() {
  if [ "$STAGE" != "phase1" ]; then
    # Batches not yet ingested, minus those whose reply is already on disk.
    "$REPO/.venv/bin/python" "$REPO/.remediation/scripts/$STAGE_SCRIPT" jobs "$STAGE" |
      while read -r id pass dir _; do [ -s "$dir/$id.$pass.json" ] || echo x; done |
      wc -l | tr -d ' '
    return
  fi
  OUTDIR="$OUTDIR" "$REPO/.venv/bin/python" - <<'PY'
import json
import os
import pathlib

plan = json.loads(pathlib.Path(".remediation/plan.json").read_text(encoding="utf-8"))
out = pathlib.Path(os.environ["OUTDIR"])
n = 0
for unit in plan["units"]:
    for lens in unit["lenses_pending"]:
        reply = out / f"{unit['id']}.{lens}.json"
        if not (reply.exists() and reply.stat().st_size):
            n += 1
print(n)
PY
}

pass_no=0
while [ "$pass_no" -lt "$MAX_PASSES" ]; do
  left="$(outstanding)"
  if [ "$left" -eq 0 ]; then
    echo "$(stamp) supervisor: nothing outstanding -- $STAGE dispatch complete"
    exit 0
  fi

  pass_no=$((pass_no + 1))
  echo "$(stamp) supervisor: pass $pass_no/$MAX_PASSES, $left outstanding"
  PI_AUDIT_PARALLEL="${PI_AUDIT_PARALLEL:-6}" "$REPO/.remediation/scripts/phase1_run.sh" || true

  after="$(outstanding)"
  echo "$(stamp) supervisor: pass $pass_no banked $((left - after)) replies, $after outstanding"

  # A pass that banked nothing means whatever is blocking has not cleared. Waiting is
  # the only lever here; the alternative is spinning through the queue, which is the
  # failure the breaker exists to stop.
  [ "$after" -eq 0 ] && continue

  # THE WAIT IS THE PART THAT HAS TO SURVIVE, AND IT WAS THE PART LEFT UNPROTECTED.
  # phase1_run.sh wraps its dispatches in `caffeinate -i`, so a pass keeps the host
  # awake while it works -- and then the supervisor slept between passes with nothing
  # holding the machine up. Measured: a 30-minute interval took 97 minutes of wall
  # clock across three host sleeps, and a run that is already days long cannot absorb
  # a 3x stretch on every gap. This is where the process spends almost all its time.
  caffeinate -i sleep "$INTERVAL"
done

echo "$(stamp) supervisor: stopped after $MAX_PASSES passes with $(outstanding) outstanding" >&2
exit 1
