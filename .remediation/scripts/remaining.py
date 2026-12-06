"""The one canonical count of what is left in `.remediation/ledger.jsonl`.

    .venv/bin/python .remediation/scripts/remaining.py

Prints every ledger row, counted by severity x state x area, then the same counts
for each `packages/<name>` prefix. NEXT.md's "remaining" figures are pasted output of
this script, never computed by hand: earlier rounds each used their own one-off
classifier, and rows fell between them (the verifier found open rows that no round's
count showed).

**Area** comes from the row's file path alone, by the first rule that matches
(`area()`; the order matters and is tested in tests/test_audit_remaining.py):

1. ``agent-notes`` -- anything under ``.agents/``.
2. ``experimental`` -- anything under ``experimental/``, its tests and README included:
   the whole tree is cut from v1 and unshipped.
3. ``tests`` -- a path with a ``tests`` directory component, or a file named
   ``test_*.py``, ``*_test.py``, ``conftest.py`` or ``*.test.ts(x)``.
4. ``docs`` -- a ``.md`` file anywhere, or anything under ``docs/`` or ``specs/``.
5. ``shipped`` -- ``packages/<name>/src/``, ``scripts/``, the installers
   (``install.sh``, ``install.ps1``), any ``Dockerfile``, any compose file
   (``docker-compose*.yml``, ``compose*.yml``), any ``.github/workflows/`` file and
   ``.claude/hooks/``.
6. ``other`` -- everything else (pyproject files, ``.env.example``, examples,
   ``.claude/settings.json``, rows with no file).
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LEDGER = REPO / ".remediation" / "ledger.jsonl"

AREAS = ("shipped", "tests", "docs", "experimental", "agent-notes", "other")
SEVERITIES = ("high", "medium", "low")
# Not closed. Every other state (fixed, not_reproduced, wont_fix, deferred, ...) is
# printed too, after these, so no row is left out of the table.
OPEN_STATES = ("open", "unresolved", "disputed")

_TEST_NAME = re.compile(r"^(test_.*\.py|.*_test\.py|conftest\.py|.*\.test\.tsx?)$")
_COMPOSE_NAME = re.compile(r"^(docker-)?compose[^/]*\.ya?ml$")
_SHIPPED_ROOT_FILES = ("install.sh", "install.ps1")
_SHIPPED_PREFIXES = ("scripts/", ".claude/hooks/")


def area(path: str | None) -> str:
    """The area of a ledger row's file, by the first matching rule (module docstring)."""
    if not path:
        return "other"
    p = path.replace("\\", "/").removeprefix("./")
    parts = p.split("/")
    name = parts[-1]
    if p.startswith(".agents/"):
        return "agent-notes"
    if p.startswith("experimental/"):
        return "experimental"
    if "tests" in parts[:-1] or _TEST_NAME.match(name):
        return "tests"
    if name.endswith(".md") or p.startswith(("docs/", "specs/")):
        return "docs"
    if (
        (len(parts) > 3 and parts[0] == "packages" and parts[2] == "src")
        or p.startswith(_SHIPPED_PREFIXES)
        or p in _SHIPPED_ROOT_FILES
        or name.startswith("Dockerfile")
        or _COMPOSE_NAME.match(name)
        or "/.github/workflows/" in f"/{p}"
    ):
        return "shipped"
    return "other"


def package(path: str | None) -> str | None:
    """`packages/<name>` for a path under packages/, else None."""
    parts = (path or "").split("/")
    return "/".join(parts[:2]) if len(parts) > 2 and parts[0] == "packages" else None


def _states(rows: Iterable[dict[str, object]]) -> list[str]:
    seen = {str(r["state"]) for r in rows}
    return [s for s in OPEN_STATES if s in seen] + sorted(seen - set(OPEN_STATES))


def table(rows: list[dict[str, object]]) -> str:
    """severity x state rows, one column per area, plus a total column."""
    counts = Counter((r["severity"], r["state"], area(r.get("file"))) for r in rows)  # type: ignore[arg-type]
    head = f"{'severity':<8} {'state':<17}" + "".join(f"{a:>13}" for a in AREAS) + f"{'total':>8}"
    out = [head, "-" * len(head)]
    for sev in SEVERITIES:
        for st in _states(r for r in rows if r["severity"] == sev):
            cells = [counts[(sev, st, a)] for a in AREAS]
            out.append(
                f"{sev:<8} {st:<17}" + "".join(f"{c:>13}" for c in cells) + f"{sum(cells):>8}"
            )
    col = [sum(1 for r in rows if area(r.get("file")) == a) for a in AREAS]  # type: ignore[arg-type]
    out.append("-" * len(head))
    out.append(f"{'all':<8} {'':<17}" + "".join(f"{c:>13}" for c in col) + f"{len(rows):>8}")
    return "\n".join(out)


def package_table(rows: list[dict[str, object]]) -> str:
    """Open / unresolved / disputed per packages/<name>, by severity and area."""
    counts: Counter[tuple[str, str, str, str]] = Counter()
    for r in rows:
        pkg = package(r.get("file"))  # type: ignore[arg-type]
        if pkg and r["state"] in OPEN_STATES:
            counts[(pkg, str(r["severity"]), area(r.get("file")), str(r["state"]))] += 1  # type: ignore[arg-type]
    head = f"{'package':<20} {'severity':<8} {'area':<13}" + "".join(
        f"{s:>11}" for s in OPEN_STATES
    )
    out = [head, "-" * len(head)]
    keys = sorted(
        {k[:3] for k in counts}, key=lambda k: (k[0], SEVERITIES.index(k[1]), AREAS.index(k[2]))
    )
    for pkg, sev, ar in keys:
        out.append(
            f"{pkg:<20} {sev:<8} {ar:<13}"
            + "".join(f"{counts[(pkg, sev, ar, s)]:>11}" for s in OPEN_STATES)
        )
    for pkg in sorted({k[0] for k in keys}):
        for sev in SEVERITIES:
            cells = [
                sum(v for k, v in counts.items() if k[0] == pkg and k[1] == sev and k[3] == s)
                for s in OPEN_STATES
            ]
            if any(cells):
                out.append(
                    f"{pkg:<20} {sev:<8} {'(all areas)':<13}" + "".join(f"{c:>11}" for c in cells)
                )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ledger", type=Path, default=LEDGER)
    args = parser.parse_args(argv)
    rows = [
        json.loads(line)
        for line in args.ledger.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    print(f"ledger: {len(rows)} rows ({args.ledger.name})\n")
    print(table(rows))
    print("\nopen / unresolved / disputed under packages/:\n")
    print(package_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
