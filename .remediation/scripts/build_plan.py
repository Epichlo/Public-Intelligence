"""Build `.remediation/plan.json` -- the Phase 1 read plan.

Units are at most 200 lines, contiguous, and split at a structural boundary wherever
the file has one. A unit that begins halfway through a function costs recall: the
worker sees a body with no signature and cannot tell a wrong operator from a correct
one applied to arguments it never saw.

Boundary sources, by language:

- **python** -- top-level `def` / `class` / statement starts, via `ast`. Falls back to
  a hard 200-line cut if the file does not parse, which is itself worth knowing.
- **markdown** -- ATX headings. 23k of the 70k contract lines are prose, and a section
  is the natural unit there.
- **everything else** -- fixed 200-line windows.

`cursor` is the index of the next pending unit. It exists so that a resuming session
reads one integer instead of scanning a file with hundreds of entries; the agent never
loads this file into context at all.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
INVENTORY = REPO / ".remediation" / "inventory.jsonl"
OUT = REPO / ".remediation" / "plan.json"

MAX_UNIT_LINES = 200
DESCOPED_PREFIXES = ("packages/website/",)
HEADING = re.compile(r"^#{1,6}\s")
BUNDLES = ["A", "B", "C"]

# Prose gets bundles A and C, not B.
#
# Markdown is 309 of the 703 units -- 44% of every dispatch in the run. Bundle B is
# state, concurrency and failure: leaks, races, missing timeouts. A markdown file has
# no runtime for any of those to occur in, so those 309 dispatches cannot find a true
# positive, and a weak model told to over-report will invent candidates that then cost
# Opus adjudication. That is the worst possible trade.
#
# A and C both stay, and both earn their place. A catches the defect CLAUDE.md says
# this repo actually has in its docs -- prose asserting behaviour the code does not
# implement, which is `dead`/`contract`. C catches credential material and stale env
# var names in documentation, which is not hypothetical here: the Tier 0 sweep found
# a private key in `VERIFY.md:213`.
#
# This is a plan decision, recorded before the run, not a completion claim. A unit
# whose `bundles_pending` never contained B is never marked as having been read by B.
BUNDLES_BY_LANGUAGE = {
    "markdown": ["A", "C"],
    "legal": ["A", "C"],
}


def python_boundaries(path: Path) -> list[int] | None:
    """1-indexed start lines of top-level constructs, or None if it will not parse."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return None
    lines = {1}
    for node in tree.body:
        lines.add(node.lineno)
        # A decorated def starts at the decorator, not the `def`.
        for dec in getattr(node, "decorator_list", []):
            lines.add(dec.lineno)
    return sorted(lines)


def markdown_boundaries(path: Path) -> list[int]:
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return sorted({1} | {i for i, ln in enumerate(text, 1) if HEADING.match(ln)})


def segment(total: int, boundaries: list[int] | None) -> list[tuple[int, int]]:
    """Cut 1..total into <=MAX_UNIT_LINES runs, preferring the given boundaries.

    **Balanced, not greedy.** Taking the largest legal unit each time and letting the
    remainder fall where it may produced a runt tail in 361 of 439 multi-unit files:
    466 units of <=20 lines, 42% of the plan, covering 6% of the contract. Each of
    those still costs three dispatches and three copies of the packet prefix.

    So the file is first divided into `n = ceil(total / MAX)` roughly equal parts, and
    each cut is then snapped to the nearest structural boundary that keeps every unit
    within budget. Same boundary-respecting behaviour, without paying dispatch
    overhead on twenty-line fragments.
    """
    if total <= 0:
        return []
    n = -(-total // MAX_UNIT_LINES)  # ceil
    if n == 1:
        return [(1, total)]

    stops = [b for b in (boundaries or []) if 1 < b <= total]
    starts = [1]
    for i in range(1, n):
        prev = starts[-1]
        ideal = round(i * total / n) + 1
        # The next unit start must keep the current unit within budget, and must
        # leave enough room for the units still to come.
        lo = max(prev + 1, total - (n - i) * MAX_UNIT_LINES + 1)
        hi = min(prev + MAX_UNIT_LINES, total)
        if hi < lo:
            hi = lo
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

    units = []
    unparseable = []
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

        for start, end in segment(rec["loc"], bounds):
            units.append(
                {
                    "id": f"U-{len(units) + 1:04d}",
                    "path": rec["path"],
                    "language": rec["language"],
                    "line_start": start,
                    "line_end": end,
                    # `bundles_planned` is immutable; `bundles_pending` drains. Progress
                    # is the difference between them. Deriving the total as units x 3
                    # instead reported 316 dispatches already done before the run began.
                    "bundles_planned": list(BUNDLES_BY_LANGUAGE.get(rec["language"], BUNDLES)),
                    "bundles_pending": list(BUNDLES_BY_LANGUAGE.get(rec["language"], BUNDLES)),
                    "state": "pending",
                }
            )

    contract_lines = sum(r["loc"] for r in in_scope)
    plan = {
        "baseline": "677bc94",
        "contract_lines": contract_lines,
        "contract_files": len(in_scope),
        "phase0_contract_lines": sum(r["loc"] for r in records if r.get("read_contract")),
        "descoped": {
            "packages/website/**": "out of Phase 1 scope by instruction; see exclusions.md"
        },
        "max_unit_lines": MAX_UNIT_LINES,
        "bundles": BUNDLES,
        "bundles_by_language": BUNDLES_BY_LANGUAGE,
        "cursor": 0,
        "units": units,
    }
    OUT.write_text(json.dumps(plan, indent=1), encoding="utf-8")

    covered = sum(u["line_end"] - u["line_start"] + 1 for u in units)
    print(f"units            {len(units)}")
    print(f"files            {len(in_scope)}")
    print(f"contract lines   {contract_lines}")
    print(f"lines covered    {covered}")
    dispatches = sum(len(u["bundles_pending"]) for u in units)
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
