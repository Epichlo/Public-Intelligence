"""Build `.remediation/plan.json` -- the Phase 1 read plan.

**A unit is a whole file.** The earlier design cut every file into 200-line slices,
which costs recall in a way that is hard to see and impossible to recover: a slice
beginning at line 201 shows a function body with no signature, so the reader cannot
tell a wrong operator from a correct one applied to arguments it never saw. At this
repo's size that trade buys nothing -- the median in-scope file is 87 lines and only
four exceed 600, so slicing was fragmenting context to solve a problem 99% of files
do not have.

Files above `MAX_UNIT_LINES` are still split, at structural boundaries, balanced
rather than greedy. Boundary sources: `ast` top-level nodes for Python, ATX headings
for markdown, fixed windows otherwise.

**One lens per pass, not three.** The protocol bundles nine lenses into three passes
because "the code slice dominates input cost and is paid once per dispatch" -- an
explicit cost compromise, and it names what the compromise costs: bundling "collapses
attention onto whichever defect is most salient". Measurement showed the slice does
not dominate cost here (it is 5% of a dispatch; fixed overhead is the rest), so the
compromise buys almost nothing and is dropped. Nine passes, each with undivided
attention on one defect class.

`cursor` is the index of the next pending unit, so a resuming session reads one
integer instead of scanning hundreds of entries. The agent never loads this file.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
INVENTORY = REPO / ".remediation" / "inventory.jsonl"
OUT = REPO / ".remediation" / "plan.json"

# A whole file, unless it is very large. Only 4 of 556 in-scope files exceed this.
MAX_UNIT_LINES = 600
DESCOPED_PREFIXES = ("packages/website/",)
HEADING = re.compile(r"^#{1,6}\s")

LENSES = [
    "correctness",
    "contract",
    "dead",
    "state",
    "concurrency",
    "failure",
    "security",
    "test_integrity",
    "config",
]

# Prose does not get the runtime lenses.
#
# Markdown is 293 of the in-scope files. `state`, `concurrency` and `failure` are
# leaks, races and missing timeouts -- a markdown file has no runtime for any of them
# to occur in, so those passes cannot produce a true positive, and a reader told to
# over-report will invent candidates that then cost adjudication.
#
# The other six stay and all earn their place. `dead` and `contract` catch the defect
# CLAUDE.md says this repo actually has in its docs: prose asserting behaviour the
# code does not implement. `security` catches credential material in documentation,
# which is not hypothetical here -- the Tier 0 sweep found a private key in
# VERIFY.md:213.
#
# This is a plan decision recorded before the run, not a completion claim. A unit
# whose `lenses_planned` never contained `concurrency` is never reported as having
# been read for concurrency.
PROSE_LENSES = ["correctness", "contract", "dead", "security", "test_integrity", "config"]
LENSES_BY_LANGUAGE = {"markdown": PROSE_LENSES, "legal": PROSE_LENSES}


def python_boundaries(path: Path) -> list[int] | None:
    """1-indexed start lines of top-level constructs, or None if it will not parse."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return None
    lines = {1}
    for node in tree.body:
        lines.add(node.lineno)
        for dec in getattr(node, "decorator_list", []):
            lines.add(dec.lineno)
    return sorted(lines)


def markdown_boundaries(path: Path) -> list[int]:
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return sorted({1} | {i for i, ln in enumerate(text, 1) if HEADING.match(ln)})


def segment(total: int, boundaries: list[int] | None) -> list[tuple[int, int]]:
    """Cut 1..total into <=MAX_UNIT_LINES runs, preferring the given boundaries.

    Balanced, not greedy: the file is divided into `ceil(total / MAX)` roughly equal
    parts and each cut snapped to the nearest structural boundary that keeps every
    part within budget. Greedy cutting leaves a runt tail carrying a full pass cost.
    """
    if total <= 0:
        return []
    n = -(-total // MAX_UNIT_LINES)
    if n == 1:
        return [(1, total)]

    stops = [b for b in (boundaries or []) if 1 < b <= total]
    starts = [1]
    for i in range(1, n):
        prev = starts[-1]
        ideal = round(i * total / n) + 1
        lo = max(prev + 1, total - (n - i) * MAX_UNIT_LINES + 1)
        hi = min(prev + MAX_UNIT_LINES, total)
        hi = max(hi, lo)
        candidates = [b for b in stops if lo <= b <= hi]
        nxt = (
            min(candidates, key=lambda b: (abs(b - ideal), b))
            if candidates
            else min(max(ideal, lo), hi)
        )
        starts.append(nxt)

    return [
        (s, (starts[i + 1] - 1) if i + 1 < len(starts) else total) for i, s in enumerate(starts)
    ]


def main() -> None:
    records = [json.loads(ln) for ln in INVENTORY.read_text(encoding="utf-8").splitlines()]

    in_scope = [
        r
        for r in records
        if r.get("read_contract")
        and not r["path"].startswith(DESCOPED_PREFIXES)
        and not r.get("binary")
        and r["loc"] > 0
    ]
    in_scope.sort(key=lambda r: r["path"])

    units: list[dict] = []
    unparseable: list[str] = []
    for rec in in_scope:
        path = REPO / rec["path"]
        if not path.exists():
            continue
        bounds: list[int] | None
        if rec["language"] == "python":
            bounds = python_boundaries(path)
            if bounds is None:
                unparseable.append(rec["path"])
        elif rec["language"] == "markdown":
            bounds = markdown_boundaries(path)
        else:
            bounds = None

        lenses = list(LENSES_BY_LANGUAGE.get(rec["language"], LENSES))
        pieces = segment(rec["loc"], bounds)
        for start, end in pieces:
            units.append(
                {
                    "id": f"U-{len(units) + 1:04d}",
                    "path": rec["path"],
                    "language": rec["language"],
                    "line_start": start,
                    "line_end": end,
                    "whole_file": len(pieces) == 1,
                    # `lenses_planned` is immutable; `lenses_pending` drains. Progress
                    # is the difference. Deriving a total any other way once reported
                    # 316 dispatches already done before the run had begun.
                    "lenses_planned": list(lenses),
                    "lenses_pending": list(lenses),
                    "state": "pending",
                }
            )

    contract_lines = sum(r["loc"] for r in in_scope)
    dispatches = sum(len(u["lenses_planned"]) for u in units)
    plan = {
        "baseline": "677bc94",
        "contract_lines": contract_lines,
        "contract_files": len(in_scope),
        "phase0_contract_lines": sum(r["loc"] for r in records if r.get("read_contract")),
        "descoped": {
            "packages/website/**": "out of Phase 1 scope by instruction; see exclusions.md"
        },
        "max_unit_lines": MAX_UNIT_LINES,
        "lenses": LENSES,
        "lenses_by_language": LENSES_BY_LANGUAGE,
        "reader_model": "opus",
        "dispatches_planned": dispatches,
        "cursor": 0,
        "units": units,
    }
    OUT.write_text(json.dumps(plan, indent=1), encoding="utf-8")

    covered = sum(u["line_end"] - u["line_start"] + 1 for u in units)
    whole = sum(1 for u in units if u["whole_file"])
    print(f"units            {len(units)}  ({whole} whole files, {len(units) - whole} split)")
    print(f"files            {len(in_scope)}")
    print(f"contract lines   {contract_lines}")
    print(f"lines covered    {covered}")
    print(f"dispatches       {dispatches}")
    print(f"mean unit lines  {covered / len(units):.1f}")
    over = [u for u in units if u["line_end"] - u["line_start"] + 1 > MAX_UNIT_LINES]
    print(f"units over cap   {len(over)}")
    if unparseable:
        print(f"python files that did not parse: {unparseable}")
    if covered != contract_lines:
        print(f"!! COVERAGE MISMATCH: {covered} covered vs {contract_lines} contract")


if __name__ == "__main__":
    main()
