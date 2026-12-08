"""Phase 1 dispatch mechanics: render a reader packet, then record the result.

The orchestrator holds no overview. It never loads `plan.json`, `ledger.jsonl`,
`graph.json` or `inventory.jsonl` into context -- this script reads them, extracts
exactly what one dispatch needs, and patches the fields that advance state.

    next                     the next pending (unit, lens), as JSON
    packet  <unit> <lens>    the full reader packet on stdout, ready to dispatch
    done    <unit> <lens>    drop that lens from the unit, advance the cursor
    stats                    progress counters, for the runner and for humans

The instruction prefix lives once in `packets/prefix.txt` and the nine lens blocks in
`packets/lenses/`. Concatenation happens here so the prefix stays byte-identical
across every dispatch: hand-maintained copies are how a prefix stops being identical,
and a varying prefix costs every prompt-cache hit in the run.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
# Calibration renders packets against a mutated copy of the tree. Only the SOURCE
# body is read from there; the plan, graph and lens text still come from the real
# repo, so a calibration packet is byte-identical to a real one except for the code.
SRC_ROOT = Path(os.environ.get("PI_AUDIT_SRC_ROOT", REPO))
REM = REPO / ".remediation"
PLAN = REM / "plan.json"
PACKETS = REM / "packets"
GRAPH = REM / "graph.json"

# How many dependency edges to name before truncating. The context block is an
# orientation aid, not an inventory; a file imported by 60 others does not become
# more comprehensible by listing all 60.
MAX_EDGES = 12


def load_plan() -> dict[str, Any]:
    return json.loads(PLAN.read_text(encoding="utf-8"))


def save_plan(plan: dict[str, Any]) -> None:
    """Write via a temp file so a kill mid-write cannot truncate the plan.

    `plan.json` is the only record of which units are done. A partial write turns a
    resumable run into a re-read of the whole repository.
    """
    tmp = PLAN.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    tmp.replace(PLAN)


def find_next(plan: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
    units = plan["units"]
    start = max(0, min(plan.get("cursor", 0), len(units)))
    for idx in range(start, len(units)):
        if units[idx]["lenses_pending"]:
            return idx, units[idx]
    # The cursor is a hint, not a guarantee. If it has run past pending work -- a
    # crash between the append and the cursor bump -- fall back to a full scan.
    for idx in range(start):
        if units[idx]["lenses_pending"]:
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
                "lens": unit["lenses_pending"][0],
                "lenses_pending": unit["lenses_pending"],
            }
        )
    )
    return 0


def context_block(path: str) -> str:
    """What this file imports, and what imports it, from the dependency graph.

    This is the half a per-file reader cannot otherwise see. A contract defect is a
    disagreement between two files, so a reader shown only one of them can at best
    guess that the other exists.
    """
    if not GRAPH.exists():
        return "(no dependency graph available)"
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))
    deps = graph.get("edges", {}).get(path, [])
    rdeps = graph.get("reverse_edges", {}).get(path, [])
    ext = graph.get("external_imports", {}).get(path, [])

    def fmt(label: str, items: list[str]) -> str:
        if not items:
            return f"{label}: none"
        shown = ", ".join(sorted(items)[:MAX_EDGES])
        more = f" (+{len(items) - MAX_EDGES} more)" if len(items) > MAX_EDGES else ""
        return f"{label}: {shown}{more}"

    return "\n".join(
        [
            fmt("imports (first-party)", deps),
            fmt("imported by", rdeps),
            fmt("third-party imports", ext),
        ]
    )


def cmd_packet(unit_id: str, lens: str, with_path: str | None = None) -> int:
    plan = load_plan()
    unit = next((u for u in plan["units"] if u["id"] == unit_id), None)
    if unit is None:
        print(f"no such unit: {unit_id}", file=sys.stderr)
        return 2
    lens_file = PACKETS / "lenses" / f"lens-{lens}.txt"
    if not lens_file.exists():
        print(f"no such lens: {lens}", file=sys.stderr)
        return 2

    src = (SRC_ROOT / unit["path"]).read_text(encoding="utf-8", errors="replace").splitlines()
    lo, hi = unit["line_start"], unit["line_end"]
    numbered = "\n".join(f"{i:>6}  {src[i - 1]}" for i in range(lo, min(hi, len(src)) + 1))
    scope = (
        "the WHOLE file"
        if unit.get("whole_file")
        else f"lines {lo}-{hi} of a larger file, split at a structural boundary"
    )

    print(
        "\n".join(
            [
                (PACKETS / "prefix.txt").read_text(encoding="utf-8").rstrip("\n"),
                "",
                "--- LENS ---",
                lens_file.read_text(encoding="utf-8").rstrip("\n"),
                "",
                "--- CONTEXT ---",
                f"file: {unit['path']}  ({unit['language']})",
                f"you are shown: {scope}",
                context_block(unit["path"]),
                "",
                "--- SOURCE ---",
                numbered,
                *_requested_block(with_path),
            ]
        )
    )
    return 0


def _requested_block(path: str | None) -> list[str]:
    """A file the reader asked for with `need`, attached on its re-dispatch.

    Empty when there is none, so every first-pass packet stays byte-identical --
    a varying packet would cost prompt-cache hits across the whole run.
    """
    if not path:
        return []
    src = (REPO / path).read_text(encoding="utf-8", errors="replace").splitlines()
    return [
        "",
        f"--- REQUESTED FILE: {path} (you asked for it; judge the file above) ---",
        "\n".join(f"{i:>6}  {line}" for i, line in enumerate(src, 1)),
    ]


def cmd_done(unit_id: str, lens: str) -> int:
    plan = load_plan()
    units = plan["units"]
    unit = next((u for u in units if u["id"] == unit_id), None)
    if unit is None:
        print(f"no such unit: {unit_id}", file=sys.stderr)
        return 2
    if lens not in unit["lenses_pending"]:
        # Idempotent: a retry after a checkpoint must not double-count or error.
        print(f"{unit_id} lens {lens} already recorded", file=sys.stderr)
    else:
        unit["lenses_pending"].remove(lens)
    if not unit["lenses_pending"]:
        unit["state"] = "read"
    found = find_next(plan)
    plan["cursor"] = found[0] if found else len(units)
    save_plan(plan)
    print(json.dumps({"id": unit_id, "lens": lens, "cursor": plan["cursor"]}))
    return 0


def cmd_stats() -> int:
    plan = load_plan()
    units = plan["units"]
    pending = [u for u in units if u["lenses_pending"]]
    left = sum(len(u["lenses_pending"]) for u in units)
    total = sum(len(u["lenses_planned"]) for u in units)
    print(
        json.dumps(
            {
                "units_total": len(units),
                "units_complete": len(units) - len(pending),
                "dispatches_planned": total,
                "dispatches_done": total - left,
                "dispatches_left": left,
                "contract_lines": plan["contract_lines"],
                "lines_fully_read": sum(
                    u["line_end"] - u["line_start"] + 1 for u in units if not u["lenses_pending"]
                ),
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
            print(f"usage: dispatch.py {cmd} <unit-id> <lens>", file=sys.stderr)
            return 2
        return cmd_packet(*args) if cmd == "packet" else cmd_done(*args)
    print(f"unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
