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
this file was the last place still expecting a bundle name.

THE ROW MUST MATCH THE PACKET CONTRACT, AND TWICE IT DID NOT. `packets/prefix.txt`
asks a reader for exactly five fields: line, claim, consequence, snippet, confidence.

- `consequence` was never stored. The prefix devotes a paragraph to demanding a
  concrete one ("a second concurrent request reads a half-written cache entry and
  returns another user's data", not "could cause problems"), every one of the first
  1,049 candidates supplied one, and all 1,049 were dropped on the floor here. It is
  the field that makes a claim adjudicable at all.
- `class` was read off the candidate, which never carries it. The lens IS the class:
  a pass looks for one defect class and the prefix forbids reporting others. So it is
  stamped from the dispatched lens rather than hopefully extracted from the reply.

The old `off_lens` flag is gone with it. It compared a field that did not exist
against the lens, so it was True on every row ever written -- and a flag that fires
on everything carries no signal. Under single-lens passes a reader has no way to
express drift anyway.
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


def rows_from_reply(
    unit_id: str, lens: str, raw: str, plan: dict[str, Any] | None = None
) -> list[dict[str, Any]] | str:
    """Validate one reply and build its candidate rows, writing nothing.

    Returns the rows, or a string naming why the reply cannot be recorded. Kept apart
    from the append so adjudication calibration builds its rows through exactly this
    code -- a second copy of the row shape is how a field goes missing in one of them.
    """
    raw = raw.strip()
    # Readers are told to emit bare JSON, but a fenced block is the most common
    # deviation and is cheaper to strip than to re-dispatch.
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()

    try:
        payload: Any = json.loads(raw)
    except json.JSONDecodeError as exc:
        return f"unparseable JSON: {exc}"

    if isinstance(payload, dict) and "need" in payload:
        return f"reader requested {payload['need']!r}"
    if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
        return "no 'candidates' list in reply"

    path = unit_path(unit_id, plan)
    rows: list[dict[str, Any]] = []
    for cand in payload["candidates"][:MAX_CANDIDATES]:
        if not isinstance(cand, dict):
            continue
        rows.append(
            {
                "unit_id": unit_id,
                "lens": lens,
                "path": path,
                "line": cand.get("line"),
                # The lens is the class. The reply is never asked for one.
                "class": lens,
                "claim": cand.get("claim"),
                "consequence": cand.get("consequence"),
                "snippet": cand.get("snippet"),
                "confidence": cand.get("confidence"),
                "state": "unadjudicated",
            }
        )
    return rows


def record_reply(
    unit_id: str,
    lens: str,
    raw: str,
    plan: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> int:
    """Validate one reply and append its candidates. Returns rows written, or -1.

    -1 means the reply was escalated rather than recorded. `extra` is merged into each
    row -- how a follow-up dispatch marks its candidates as such.
    """
    rows = rows_from_reply(unit_id, lens, raw, plan)
    if isinstance(rows, str):
        escalate(unit_id, lens, rows, raw.strip())
        return -1
    with CANDIDATES.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(dict(row, **(extra or {}))) + "\n")
    return len(rows)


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
