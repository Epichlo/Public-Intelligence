"""Append one worker's candidates to `candidates.jsonl`, then report the backlog.

Usage:  record.py <unit-id> <bundle>  < worker-output.json

Candidates land here, never in the ledger. Only adjudication promotes, and only Opus
adjudicates -- a worker that could write the ledger would be certifying its own
output, which is the one thing the protocol forbids everywhere it appears.

The worker's JSON is validated on the way in. A malformed reply is recorded to
`escalated.jsonl` rather than dropped: a unit that produced nothing because the model
returned prose is not the same as a unit that produced nothing because the code is
clean, and only one of those is a result.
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

VALID_CLASSES = {
    "A": {"correctness", "contract", "dead"},
    "B": {"state", "concurrency", "failure"},
    "C": {"security", "test_integrity", "config"},
}


def unit_path(unit_id: str) -> str:
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    unit = next((u for u in plan["units"] if u["id"] == unit_id), None)
    return unit["path"] if unit else "?"


def escalate(unit_id: str, bundle: str, reason: str, raw: str) -> int:
    with ESCALATED.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({"unit_id": unit_id, "bundle": bundle, "reason": reason, "raw": raw[:2000]})
            + "\n"
        )
    print(f"ESCALATED {unit_id}/{bundle}: {reason}", file=sys.stderr)
    return 1


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: record.py <unit-id> <bundle>  < worker-output.json", file=sys.stderr)
        return 2
    unit_id, bundle = argv[0], argv[1].upper()
    raw = sys.stdin.read().strip()

    # Workers are told to emit bare JSON, but a fenced block is the most common
    # deviation and is cheaper to strip than to re-dispatch.
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()

    try:
        payload: Any = json.loads(raw)
    except json.JSONDecodeError as exc:
        return escalate(unit_id, bundle, f"unparseable JSON: {exc}", raw)

    if isinstance(payload, dict) and "need" in payload:
        return escalate(unit_id, bundle, f"worker requested {payload['need']!r}", raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
        return escalate(unit_id, bundle, "no 'candidates' list in reply", raw)

    path = unit_path(unit_id)
    allowed = VALID_CLASSES.get(bundle, set())
    written = 0
    with CANDIDATES.open("a", encoding="utf-8") as fh:
        for cand in payload["candidates"][:15]:
            if not isinstance(cand, dict):
                continue
            row = {
                "unit_id": unit_id,
                "bundle": bundle,
                "path": path,
                "line": cand.get("line"),
                "class": cand.get("class"),
                "claim": cand.get("claim"),
                "snippet": cand.get("snippet"),
                # A class outside the dispatched bundle means the worker drifted off
                # its lens. Kept, but flagged, because it is calibration data.
                "off_bundle": cand.get("class") not in allowed,
                "state": "unadjudicated",
            }
            fh.write(json.dumps(row) + "\n")
            written += 1

    backlog = sum(1 for _ in CANDIDATES.open(encoding="utf-8")) if CANDIDATES.exists() else 0
    print(
        json.dumps(
            {
                "unit_id": unit_id,
                "bundle": bundle,
                "recorded": written,
                "backlog": backlog,
                "adjudicate_now": backlog >= 20,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
