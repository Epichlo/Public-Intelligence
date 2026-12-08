"""Tally why the dispatches in a reply directory failed.

A halt must name its own cause. Telling a reader to go and inspect a .failed file is
how a SIGKILLed, quarantined `claude` binary spent nine hours being reported as a
rate limit: the run summary said only that dispatches had failed, and a guess filled
in the rest. Whatever the cause is, it is already written in these files.

Usage:  summarize_failures.py <reply-dir> [max-rows]
"""

from __future__ import annotations

import collections
import pathlib
import sys

MARKERS = ("--- stdout ---", "--- stderr ---")


def first_line(text: str) -> str:
    """The first non-empty line of output, whichever stream carried it."""
    if any(marker in text for marker in MARKERS):
        for marker in MARKERS:
            if marker in text:
                chunk = text.split(marker, 1)[1].split("---", 1)[0].strip()
                if chunk:
                    return chunk.splitlines()[0][:90]
        # Structured artifact whose streams were both empty. That is itself the
        # signal -- a process killed before it could speak, as a quarantined binary
        # is. Falling through to the raw text here would echo the `rc=` line back as
        # though it were output, hiding exactly the case worth seeing.
        return ""
    # Pre-2026-09-23 artifacts hold a bare body with no rc and no markers.
    stripped = text.strip()
    return stripped.splitlines()[0][:90] if stripped else ""


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: summarize_failures.py <reply-dir> [max-rows]", file=sys.stderr)
        return 2
    outdir = pathlib.Path(argv[0])
    limit = int(argv[1]) if len(argv) > 1 else 5

    tally: collections.Counter[tuple[str, str]] = collections.Counter()
    for path in outdir.glob("*.failed"):
        text = path.read_text(encoding="utf-8", errors="replace")
        rc = next((ln[3:] for ln in text.splitlines() if ln.startswith("rc=")), "?")
        tally[(rc, first_line(text) or "(no output)")] += 1

    if not tally:
        print("    (no failure artifacts -- the breaker tripped before any dispatch ran)")
        return 0
    for (rc, body), count in tally.most_common(limit):
        print(f"    {count:5} x  rc={rc}  {body}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
