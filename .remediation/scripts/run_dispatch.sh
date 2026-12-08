#!/usr/bin/env bash
# One dispatch: render a packet, send it to a cold reader, save the raw reply.
#
#   run_dispatch.sh <unit-id> <lens> <out-dir> [src-root|-] [renderer]
#
# The renderer is a script in this directory answering `packet <a> <b>`; it defaults
# to dispatch.py (a phase-1 reader packet). Adjudication passes adjudicate.py, whose
# <a> <b> are a batch id and a pass name. Everything below -- the breaker, the
# self-describing failure artifact, the neutral directory -- is shared, because it is
# the part that was learned by getting it wrong and must not be relearned per stage.
#
# Exit codes:
#   0   reply saved (or already present)
#   1   failure; whatever came back is kept as .failed for inspection
#
# A dispatch either produces a reply or fails. There is no retry, no backoff and no
# special case for any particular kind of failure. If a run stops early, restart it:
# the skip-if-present check below makes that cheap, because completed dispatches are
# never redone.
#
# THERE IS ONE CIRCUIT BREAKER, AND IT IS NOT LIMIT HANDLING. After
# PI_AUDIT_MAX_CONSECUTIVE_FAILURES dispatches fail in a row, the run stops trying.
# It does not classify the failure, sleep, or retry -- it gives up, which is the
# opposite of the retry machinery that was deliberately removed.
#
# It exists because the first real phase-1 run met a session limit nine dispatches in
# and then spent 4,145 more attempts failing against it, one per pending pair, before
# reporting "22 replies on disk" as though it had run. Every one of those attempts
# was free of tokens and full of noise, and the queue was consumed to produce it. A
# systemic failure -- a limit, a bad credential, a broken renderer -- looks identical
# from here, and continuing is waste under all of them.
#
# Two things here are load-bearing, and both were learned by getting them wrong.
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
set -u

UNIT="$1"; LENS="$2"; OUTDIR="$3"; SRC_ROOT="${4:-}"; RENDER="${5:-dispatch.py}"
[ "$SRC_ROOT" = "-" ] && SRC_ROOT=""
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
NEUTRAL="$(mktemp -d)"
trap 'rm -rf "$NEUTRAL"' EXIT

mkdir -p "$OUTDIR"
OUT="$OUTDIR/$UNIT.$LENS.json"
HALT="$OUTDIR/.halt"
STREAK="$OUTDIR/.streak"
MAX_STREAK="${PI_AUDIT_MAX_CONSECUTIVE_FAILURES:-25}"

# The run has been declared systemically broken. Exit before spending anything, and
# leave no artifact, so this pair stays pending and a later run simply picks it up.
[ -e "$HALT" ] && exit 0

# Every failure exits through here, so no failure path can bypass the breaker. A
# renderer that cannot produce a packet is as systemic as a limit, and was the case
# the first version of this missed.
fail() {
  echo "FAIL $UNIT/$LENS $1" >&2
  # Every failure leaves a self-describing artifact, including the ones that never
  # reached the model. A render failure used to leave nothing at all, so a halt
  # caused by it reported "no failure artifacts" and named no cause. The guard keeps
  # the richer artifact the dispatch branch has already written.
  [ -s "$OUT.failed" ] || printf 'rc=?\n--- stdout ---\n\n--- stderr ---\n%s\n' "$1" \
    >"$OUT.failed" 2>/dev/null
  # One byte per consecutive failure. O_APPEND of a single byte is atomic enough for
  # a heuristic shared by a handful of xargs workers: this counts failures, it does
  # not account for them.
  printf F >>"$STREAK"
  if [ "$(wc -c <"$STREAK" | tr -d ' ')" -ge "$MAX_STREAK" ]; then
    : >"$HALT"
    echo "HALT: $MAX_STREAK consecutive failures -- stopping the run" >&2
  fi
  exit 1
}

# Resume hygiene: a completed dispatch is never redone, so restarting a stopped run
# costs only what is actually still missing.
[ -s "$OUT" ] && exit 0

if [ -n "$SRC_ROOT" ]; then
  PI_AUDIT_SRC_ROOT="$SRC_ROOT" PI_CALIB_ROOT="$SRC_ROOT" "$REPO/.venv/bin/python" \
    "$REPO/.remediation/scripts/$RENDER" packet "$UNIT" "$LENS" > "$NEUTRAL/packet.txt" ||
    fail "packet render failed"
else
  "$REPO/.venv/bin/python" \
    "$REPO/.remediation/scripts/$RENDER" packet "$UNIT" "$LENS" > "$NEUTRAL/packet.txt" ||
    fail "packet render failed"
fi

cd "$NEUTRAL" || exit 1
claude -p "$(cat packet.txt)" \
  --model opus --max-turns 1 --allowed-tools "" \
  > reply.txt 2>err.txt
rc=$?

if [ $rc -ne 0 ] || [ ! -s reply.txt ]; then
  # THE ARTIFACT MUST SAY WHY, NOT JUST THAT. This used to copy stdout alone, so a
  # SIGKILLed dispatch left a zero-byte file -- indistinguishable from any other
  # failure, and read by a human as the last cause they had seen. A quarantined
  # binary was killed on launch for nine hours while the run was reported as rate
  # limited, because an empty file cannot contradict a guess.
  {
    echo "rc=$rc"
    echo "--- stdout ---"
    cat reply.txt
    echo "--- stderr ---"
    cat err.txt
  } >"$OUT.failed" 2>/dev/null
  fail "rc=$rc"
fi

: >"$STREAK"
cp reply.txt "$OUT"
echo "ok $UNIT/$LENS ($(wc -c < "$OUT" | tr -d ' ') bytes)"
