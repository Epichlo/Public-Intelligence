"""Rebuild `candidates.jsonl` from the raw phase-1 replies.

`candidates.jsonl` is a projection of `phase1-out/`, not an original. The replies are
the evidence; this file is a view over them shaped for adjudication. That makes it
safe to rebuild when the projection is found to be wrong -- which it was: the first
1,049 rows dropped every `consequence` the readers produced, and stamped `class` from
a field the packet never asks for.

Adjudication verdicts are NOT derivable from the replies, so they are carried across
a rebuild. A row is matched on (unit_id, lens, line, claim); anything already judged
keeps its state and its reason, and anything new arrives unadjudicated. A rebuild
that silently reset verdicts would cost exactly the work the ledger exists to hold.

Usage:  rebuild_candidates.py [--dry-run]
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
REM = REPO / ".remediation"
OUTDIR = REM / "phase1-out"
CANDIDATES = REM / "candidates.jsonl"
PLAN = REM / "plan.json"

OUT_RE = re.compile(r"^(?P<unit>U-\d+)\.(?P<lens>\w+)\.json$")
MAX_CANDIDATES = 15
CARRIED = ("state", "reason", "adjudicated_at", "ledger_id")


def key(row: dict) -> tuple:
    return (row.get("unit_id"), row.get("lens"), row.get("line"), row.get("claim"))


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv

    prior: dict[tuple, dict] = {}
    if CANDIDATES.exists():
        for line in CANDIDATES.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                prior[key(row)] = row

    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    path_of = {u["id"]: u["path"] for u in plan["units"]}

    rebuilt: list[dict] = []
    malformed = 0
    for path in sorted(OUTDIR.glob("*.json")):
        m = OUT_RE.match(path.name)
        if not m:
            continue
        raw = path.read_text(encoding="utf-8").strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            malformed += 1
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
            continue
        unit_id, lens = m["unit"], m["lens"]
        for cand in payload["candidates"][:MAX_CANDIDATES]:
            if not isinstance(cand, dict):
                continue
            row = {
                "unit_id": unit_id,
                "lens": lens,
                "path": path_of.get(unit_id, "?"),
                "line": cand.get("line"),
                "class": lens,
                "claim": cand.get("claim"),
                "consequence": cand.get("consequence"),
                "snippet": cand.get("snippet"),
                "confidence": cand.get("confidence"),
                "state": "unadjudicated",
            }
            was = prior.get(key(row))
            if was:
                for field in CARRIED:
                    if field in was:
                        row[field] = was[field]
            rebuilt.append(row)

    judged = sum(1 for r in rebuilt if r["state"] != "unadjudicated")
    with_cons = sum(1 for r in rebuilt if r["consequence"])
    report = {
        "rebuilt": len(rebuilt),
        "previously": len(prior),
        "with_consequence": with_cons,
        "verdicts_carried": judged,
        "malformed_replies": malformed,
        "dry_run": dry,
    }
    if not dry:
        CANDIDATES.write_text(
            "".join(json.dumps(r) + "\n" for r in rebuilt),
            encoding="utf-8",
        )
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
