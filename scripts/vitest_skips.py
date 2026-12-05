#!/usr/bin/env python3
"""Turn a vitest JSON report into the gate's UNVERIFIED entries, one per line.

`scripts/verify.sh` runs the website tests with `--reporter=json` and adds each
line this prints to its SKIPPED list, which the receipt records. Vitest exits 0
when a test skips, so without this a skipped check looked exactly like a passed
one -- which is how the LAN-peer checks in dashboard-processes.test.ts went
unreported on runners without a LAN address. "A check you could not run is
UNVERIFIED, never PASS" (VERIFY.md).

A test may say why it skipped by setting `ctx.task.meta.unverified`; the reason is
appended.

Exits non-zero, printing nothing to stdout, when the report is missing, unreadable,
or its skip count disagrees with its per-test results: the gate then cannot know
what ran, and must fail rather than guess.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

NOT_RUN = {"skipped", "pending", "todo", "disabled"}


def _clean(text: str) -> str:
    # The receipt prints entries inside JSON string quotes, unescaped.
    return re.sub(r"\s+", " ", re.sub(r'["\\]', "'", text)).strip()


def unverified(report: dict[str, object]) -> list[str]:
    """The entries for every test in `report` that did not run."""
    lines: list[str] = []
    results = report.get("testResults")
    if not isinstance(results, list):
        raise ValueError("report has no testResults list")
    for suite in results:
        name = Path(str(suite.get("name", "?"))).name
        for test in suite.get("assertionResults", []):
            if test.get("status") not in NOT_RUN:
                continue
            line = f"UNVERIFIED: website test {name} > {test.get('fullName', '?')}"
            meta = test.get("meta")
            reason = meta.get("unverified") if isinstance(meta, dict) else None
            if reason:
                line += f" ({reason})"
            lines.append(_clean(line))
    expected = int(str(report.get("numPendingTests", 0))) + int(str(report.get("numTodoTests", 0)))
    if expected != len(lines):
        raise ValueError(f"report counts {expected} skipped tests but lists {len(lines)}")
    return lines


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: vitest_skips.py REPORT.json", file=sys.stderr)
        return 2
    try:
        report = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        lines = unverified(report)
    except (OSError, ValueError, AttributeError, TypeError) as error:
        print(f"vitest_skips: cannot read {argv[1]}: {error}", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
