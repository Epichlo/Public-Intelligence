#!/usr/bin/env bash
# .remediation/runner.sh -- one unit per invocation, forever.
#
# No budget logic. When the limit hits, `claude` exits non-zero, we sleep and retry;
# when the limit returns the loop resumes. Continuity lives in plan.json,
# candidates.jsonl, ledger.jsonl, NEXT.md and git -- nowhere else.
set -u

cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
DISPATCH="$PY .remediation/scripts/dispatch.py"
NOPROG=0

while :; do
  LEFT=$($DISPATCH stats | sed -n 's/.*"dispatches_left": \([0-9]*\).*/\1/p')
  if [ -z "$LEFT" ] || [ "$LEFT" -eq 0 ]; then
    echo "$(date -Is) plan complete" >>.remediation/run.log
    exit 0
  fi
  BEFORE=$LEFT

  claude -p "$(cat .remediation/NEXT.md)" \
    --model opus --permission-mode acceptEdits --max-turns 6 \
    >>.remediation/run.log 2>&1
  rc=$?

  if [ $rc -eq 0 ]; then
    git add -A && git commit -q -m "audit checkpoint" --allow-empty
  else
    # Never commit partial state: a killed agent leaves a half-written unit, and
    # recording that as a checkpoint is worse than losing it.
    git reset -q --hard HEAD && git clean -fdq
    echo "$(date -Is) rc=$rc -- sleeping 30m" >>.remediation/run.log
    sleep 1800
    continue
  fi

  AFTER=$($DISPATCH stats | sed -n 's/.*"dispatches_left": \([0-9]*\).*/\1/p')
  if [ "$AFTER" -ge "$BEFORE" ]; then
    # An agent that exits clean but completes no unit is an infinite spend loop.
    NOPROG=$((NOPROG + 1))
    echo "$(date -Is) no progress ($NOPROG/3)" >>.remediation/run.log
    [ $NOPROG -ge 3 ] && { echo "HALT: no progress in 3 cycles" >&2; exit 2; }
  else
    NOPROG=0
  fi
done
