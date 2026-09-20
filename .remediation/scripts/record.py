"""Append one reader's candidates to `candidates.jsonl`, then report the backlog.

Usage:  record.py <unit-id> <lens>  < reader-output.json

Candidates land here, never in the ledger. Only adjudication promotes, and only Opus
adjudicates -- a reader that could write the ledger would be certifying its own
output, which is the one thing the protocol forbids everywhere it appears.

The reader's JSON is validated on the way in. A malformed reply is recorded to
`escalated.jsonl` rather than dropped: a unit that produced nothing because the model
returned prose is not the same as a unit that produced nothing because the code is
clean, and only one of those is a result.

This module is keyed on LENSES, not on the A/B/C bundles the first design used. The
2026-09-05 redesign replaced three bundled passes with nine single-lens passes, and
this file was the last place still expecting a bundle name. Left as it was, every
candidate in the run would have been stamped `off_bundle` -- `VALID_CLASSES.get()`
on a lens name returns the empty set, so nothing matches and every row is flagged.
A flag that fires on everything carries no signal.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
REM = REPO / ".remediation"
CANDIDATES = REM / "candidates.jsonl"
ESCALATED = REM / "escalated.jsonl"
PLAN = REM / "plan.json"

# Cap per dispatch. A reader that returns fifty findings for one file has stopped
# discriminating, and the tail is noise that adjudication pays for.
MAX_CANDIDATES = 15


def _plan() -> dict[str, Any]:
    return json.loads(PLAN.read_text(encoding="utf-8"))


def unit_path(unit_id: str, plan: dict[str, Any] | None = None) -> str:
    plan = plan or _plan()
    unit = next((u for u in plan["units"] if u["id"] == unit_id), None)
    return unit["path"] if unit else "?"


def escalate(unit_id: str, lens: str, reason: str, raw: str) -> int:
    with ESCALATED.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({"unit_id": unit_id, "lens": lens, "reason": reason, "raw": raw[:2000]})
            + "\n"
        )
    print(f"ESCALATED {unit_id}/{lens}: {reason}", file=sys.stderr)
    return 1


def record_reply(unit_id: str, lens: str, raw: str, plan: dict[str, Any] | None = None) -> int:
    """Validate one reply and append its candidates. Returns rows written, or -1.

    -1 means the reply was escalated rather than recorded.
    """
    raw = raw.strip()
    # Readers are told to emit bare JSON, but a fenced block is the most common
    # deviation and is cheaper to strip than to re-dispatch.
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()

    try:
        payload: Any = json.loads(raw)
    except json.JSONDecodeError as exc:
        escalate(unit_id, lens, f"unparseable JSON: {exc}", raw)
        return -1

    if isinstance(payload, dict) and "need" in payload:
        escalate(unit_id, lens, f"reader requested {payload['need']!r}", raw)
        return -1
    if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
        escalate(unit_id, lens, "no 'candidates' list in reply", raw)
        return -1

    path = unit_path(unit_id, plan)
    written = 0
    with CANDIDATES.open("a", encoding="utf-8") as fh:
        for cand in payload["candidates"][:MAX_CANDIDATES]:
            if not isinstance(cand, dict):
                continue
            row = {
                "unit_id": unit_id,
                "lens": lens,
                "path": path,
                "line": cand.get("line"),
                "class": cand.get("class"),
                "claim": cand.get("claim"),
                "snippet": cand.get("snippet"),
                "confidence": cand.get("confidence"),
                # A class other than the dispatched lens means the reader drifted off
                # its lens. Kept, but flagged, because it is calibration data -- and
                # because calibration showed cross-lens hits are often the real find
                # (CAL-17 was missed by `config` and caught by three other lenses).
                "off_lens": cand.get("class") != lens,
                "state": "unadjudicated",
            }
            fh.write(json.dumps(row) + "\n")
            written += 1
    return written


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: record.py <unit-id> <lens>  < reader-output.json", file=sys.stderr)
        return 2
    unit_id, lens = argv[0], argv[1]
    plan = _plan()
    if lens not in plan["lenses"]:
        print(f"unknown lens {lens!r}; expected one of {plan['lenses']}", file=sys.stderr)
        return 2

    written = record_reply(unit_id, lens, sys.stdin.read(), plan)
    if written < 0:
        return 1

    backlog = sum(1 for _ in CANDIDATES.open(encoding="utf-8")) if CANDIDATES.exists() else 0
    print(
        json.dumps(
            {
                "unit_id": unit_id,
                "lens": lens,
                "recorded": written,
                "backlog": backlog,
                "adjudicate_now": backlog >= 20,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
