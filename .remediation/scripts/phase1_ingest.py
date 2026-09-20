"""Ingest phase-1 replies into `candidates.jsonl` and advance `plan.json`.

Run after (or alongside) `phase1_run.sh`. Dispatching and recording are separate
steps on purpose: a dispatch that produced a reply is worth keeping even if the
recorder later rejects it, and a recorder crash must not cost the tokens again.

Idempotent by construction. A reply is ingested only while its lens is still pending
for its unit, and ingesting removes that lens -- so re-running over the same
directory records nothing twice. That is the same rule `dispatch.py done` applies,
reached through the same functions rather than a second copy of them.

The plan is loaded once and saved once. `dispatch.py done` is a fine interface for a
single unit; paying 4,167 interpreter starts to use it would not be.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from dispatch import find_next, load_plan, save_plan
from record import record_reply

REPO = Path(__file__).resolve().parents[2]
REM = REPO / ".remediation"
OUTDIR = REM / "phase1-out"

OUT_RE = re.compile(r"^(?P<unit>U-\d+)\.(?P<lens>\w+)\.json$")


def main() -> int:
    if not OUTDIR.exists():
        print(f"no reply directory at {OUTDIR}", file=sys.stderr)
        return 2

    plan = load_plan()
    units = {u["id"]: u for u in plan["units"]}
    ingested = escalated = already = unknown = 0
    rows = 0

    for path in sorted(OUTDIR.glob("*.json")):
        m = OUT_RE.match(path.name)
        if not m:
            continue
        unit_id, lens = m["unit"], m["lens"]
        unit = units.get(unit_id)
        if unit is None:
            unknown += 1
            continue
        if lens not in unit["lenses_pending"]:
            already += 1
            continue

        written = record_reply(unit_id, lens, path.read_text(encoding="utf-8"), plan)
        if written < 0:
            # Escalated, not dropped. The lens is still consumed: the dispatch
            # happened and its failure is now on record in escalated.jsonl, which is
            # where a re-read is decided from. Leaving it pending would make the
            # next run re-dispatch it forever against the same unparseable model.
            escalated += 1
        else:
            ingested += 1
            rows += written
        unit["lenses_pending"].remove(lens)
        if not unit["lenses_pending"]:
            unit["state"] = "read"

    found = find_next(plan)
    plan["cursor"] = found[0] if found else len(plan["units"])
    save_plan(plan)

    left = sum(len(u["lenses_pending"]) for u in plan["units"])
    print(
        json.dumps(
            {
                "ingested": ingested,
                "candidates_written": rows,
                "escalated": escalated,
                "already_recorded": already,
                "unknown_unit": unknown,
                "dispatches_left": left,
                "cursor": plan["cursor"],
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
