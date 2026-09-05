"""Phase 1 dispatch mechanics: render a worker packet, then record the result.

The orchestrator holds no overview. It never loads `plan.json`, `ledger.jsonl`,
`graph.json` or `inventory.jsonl` into context -- this script reads them, extracts
exactly what one dispatch needs, and patches the two fields that advance state.

Subcommands:

    next                      the next pending (unit, bundle), as JSON
    packet  <unit> <bundle>   the full worker packet on stdout, ready to dispatch
    done    <unit> <bundle>   drop that bundle from the unit, advance the cursor
    stats                     progress counters, for the runner and for humans

The packet's instruction prefix is stored once, in `packets/prefix.txt`, and
concatenated here. Three hand-maintained copies of a prefix is how a prefix stops
being byte-identical, and a varying prefix costs every cache hit in the run.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
REM = REPO / ".remediation"
PLAN = REM / "plan.json"
PACKETS = REM / "packets"


def load_plan() -> dict[str, Any]:
    return json.loads(PLAN.read_text(encoding="utf-8"))


def save_plan(plan: dict[str, Any]) -> None:
    """Write via a temp file so a kill mid-write cannot truncate the plan.

    Durability matters more here than anywhere else in the run: `plan.json` is the
    only record of which units are done. A partial write turns a resumable run into
    a re-read of the whole repository.
    """
    tmp = PLAN.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    tmp.replace(PLAN)


def find_next(plan: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
    units = plan["units"]
    start = max(0, min(plan.get("cursor", 0), len(units)))
    for idx in range(start, len(units)):
        if units[idx]["bundles_pending"]:
            return idx, units[idx]
    # The cursor is a hint, not a guarantee. If it has run past pending work --
    # a crash between the append and the cursor bump -- fall back to a scan.
    for idx in range(0, start):
        if units[idx]["bundles_pending"]:
            return idx, units[idx]
    return None


def cmd_next() -> int:
    found = find_next(load_plan())
    if found is None:
        print(json.dumps({"done": True}))
        return 0
    idx, unit = found
    print(
        json.dumps(
            {
                "index": idx,
                "id": unit["id"],
                "path": unit["path"],
                "line_start": unit["line_start"],
                "line_end": unit["line_end"],
                "bundle": unit["bundles_pending"][0],
                "bundles_pending": unit["bundles_pending"],
            }
        )
    )
    return 0


def cmd_packet(unit_id: str, bundle: str) -> int:
    plan = load_plan()
    unit = next((u for u in plan["units"] if u["id"] == unit_id), None)
    if unit is None:
        print(f"no such unit: {unit_id}", file=sys.stderr)
        return 2
    bundle_file = PACKETS / f"bundle-{bundle.upper()}.txt"
    if not bundle_file.exists():
        print(f"no such bundle: {bundle}", file=sys.stderr)
        return 2

    src = (REPO / unit["path"]).read_text(encoding="utf-8", errors="replace").splitlines()
    lo, hi = unit["line_start"], unit["line_end"]
    numbered = "\n".join(f"{i:>6}  {src[i - 1]}" for i in range(lo, min(hi, len(src)) + 1))

    out = [
        (PACKETS / "prefix.txt").read_text(encoding="utf-8").rstrip("\n"),
        "",
        "--- BUNDLE ---",
        bundle_file.read_text(encoding="utf-8").rstrip("\n"),
        "",
        "--- SLICE ---",
        f"file: {unit['path']}  lines: {lo}-{hi}",
        numbered,
    ]
    print("\n".join(out))
    return 0


def cmd_done(unit_id: str, bundle: str) -> int:
    plan = load_plan()
    units = plan["units"]
    idx = next((i for i, u in enumerate(units) if u["id"] == unit_id), None)
    if idx is None:
        print(f"no such unit: {unit_id}", file=sys.stderr)
        return 2
    unit = units[idx]
    bundle = bundle.upper()
    if bundle not in unit["bundles_pending"]:
        # Idempotent: a retry after a checkpoint must not double-count or error.
        print(f"{unit_id} bundle {bundle} already recorded", file=sys.stderr)
    else:
        unit["bundles_pending"].remove(bundle)
    if not unit["bundles_pending"]:
        unit["state"] = "read"
    found = find_next(plan)
    plan["cursor"] = found[0] if found else len(units)
    save_plan(plan)
    print(json.dumps({"id": unit_id, "bundle": bundle, "cursor": plan["cursor"]}))
    return 0


def cmd_stats() -> int:
    plan = load_plan()
    units = plan["units"]
    pending_units = [u for u in units if u["bundles_pending"]]
    dispatches_left = sum(len(u["bundles_pending"]) for u in units)
    total_dispatches = sum(len(u.get("bundles_planned", plan["bundles"])) for u in units)
    lines_read = sum(u["line_end"] - u["line_start"] + 1 for u in units if not u["bundles_pending"])
    print(
        json.dumps(
            {
                "units_total": len(units),
                "units_complete": len(units) - len(pending_units),
                "dispatches_left": dispatches_left,
                "dispatches_done": total_dispatches - dispatches_left,
                "contract_lines": plan["contract_lines"],
                "lines_fully_read": lines_read,
                "cursor": plan.get("cursor", 0),
            },
            indent=1,
        )
    )
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "next":
        return cmd_next()
    if cmd == "stats":
        return cmd_stats()
    if cmd in ("packet", "done"):
        if len(args) != 2:
            print(f"usage: dispatch.py {cmd} <unit-id> <bundle>", file=sys.stderr)
            return 2
        return cmd_packet(*args) if cmd == "packet" else cmd_done(*args)
    print(f"unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
