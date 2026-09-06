#!/usr/bin/env bash
# One dispatch: render a packet, send it to a cold reader, save the raw reply.
#
#   run_dispatch.sh <unit-id> <lens> <out-dir> [src-root]
#
# Exit codes:
#   0   reply saved (or already present)
#   75  RETRYABLE -- session limit or host sleep. No output is kept, so the next
#       pass re-runs this dispatch. EX_TEMPFAIL, by convention.
#   1   real failure; the reply is kept as .failed for inspection.
#
# Three things here are load-bearing, and all three were learned by getting them
# wrong on the first calibration run.
#
# THE READER RUNS FROM A NEUTRAL DIRECTORY. `claude -p` invoked inside the repo
# inherits .claude/settings.json -- defaultMode "plan", the SessionStart hook, the
# Stop hook, CLAUDE.md. The first probe did exactly that and answered with prose
# about a stale gate bundle instead of JSON. The packet is self-contained by design,
# so the reader needs none of it and is actively harmed by all of it.
#
# THE READER GETS NO TOOLS. `--allowed-tools ""` enforces the protocol's rule that
# workers never explore: no file reads, no grep, no commands. A reader that can
# wander stops being a reader of the file it was handed.
#
# A LIMIT IS NOT A RESULT. The first run wrote 161 `.failed` files that all said
# "You've hit your session limit", and the scorer then read 19 replies as though
# they were the whole run and reported 3/20 -- infrastructure failure dressed up as
# a recall measurement. Retryable conditions now leave no artifact at all.
set -u

UNIT="$1"; LENS="$2"; OUTDIR="$3"; SRC_ROOT="${4:-}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
NEUTRAL="$(mktemp -d)"
trap 'rm -rf "$NEUTRAL"' EXIT

mkdir -p "$OUTDIR"
OUT="$OUTDIR/$UNIT.$LENS.json"
[ -s "$OUT" ] && exit 0

if [ -n "$SRC_ROOT" ]; then
  PI_AUDIT_SRC_ROOT="$SRC_ROOT" "$REPO/.venv/bin/python" \
    "$REPO/.remediation/scripts/dispatch.py" packet "$UNIT" "$LENS" > "$NEUTRAL/packet.txt" || exit 1
else
  "$REPO/.venv/bin/python" \
    "$REPO/.remediation/scripts/dispatch.py" packet "$UNIT" "$LENS" > "$NEUTRAL/packet.txt" || exit 1
fi

cd "$NEUTRAL" || exit 1
claude -p "$(cat packet.txt)" \
  --model opus --max-turns 1 --allowed-tools "" \
  > reply.txt 2>err.txt
rc=$?

# Retryable: the run did not fail, it did not happen.
if grep -qiE "hit your (session|usage) limit|went to sleep mid-response|rate.?limit|overloaded" \
     reply.txt err.txt 2>/dev/null; then
  echo "RETRY $UNIT/$LENS -- $(head -c 80 reply.txt | tr -d '\n')" >&2
  exit 75
fi

if [ $rc -ne 0 ] || [ ! -s reply.txt ]; then
  cp reply.txt "$OUT.failed" 2>/dev/null
  echo "FAIL $UNIT/$LENS rc=$rc" >&2
  exit 1
fi

cp reply.txt "$OUT"
echo "ok $UNIT/$LENS ($(wc -c < "$OUT" | tr -d ' ') bytes)"
