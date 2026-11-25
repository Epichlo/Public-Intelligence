"""Re-check the `file:line` citations in closed model rows against the current tree.

`recheck_tool_rows.py` re-runs the tool for tool rows. Model rows had nothing: their
evidence cites lines in prose (`install.ps1 starts the daemon ... (:450)`), and a later
commit that moves the code makes the citation point at something else while the row
still reads as checked. M-cc24ce0056 cited install.ps1 :450 and :529-536 when the code
was at :466 and :545-552 -- stale on the day it was written, and in bounds, so only a
recorded snippet could have caught it.

For every ledger row that is not `lens: tool`, has `fix_evidence`, and is closed
(`fixed`, `not_reproduced`, `wont_fix`), each citation in the evidence is checked:

* the cited file exists: a repo path, else a tracked file ending in the written
  path, else (``starlette/middleware/cors.py``) a file in the interpreter's
  site-packages. A partial name that several files end in holds if it holds in one;
  the row's own package decides which counts as the row's own file;
* the line, or every line of a range, is in bounds;
* a snippet recorded for the citation appears within WINDOW lines of it.

Citation grammar (everything else is prose and is ignored):

* ``path.ext:N`` or ``path.ext:N-M`` -- a path, possibly partial, with a known
  extension (EXTENSIONS);
* a bare ``:N`` / ``:N-M`` after ``(``, ``at ``, ``now ``, ``, `` or ``and `` binds to
  the file most recently named in the evidence, with or without a line;
* a snippet is a backtick span written directly after the citation
  (``install.ps1:466 `-WorkingDirectory $NodeDir` ``) or directly before a
  parenthesised one (`` `-WorkingDirectory $NodeDir` (install.ps1:466) ``). It is
  matched whitespace-insensitively, and ``...`` in it elides anything;
* history is not checked: ``scanned at <sha> path:N``, ``recorded :N``, ``was :N``,
  ``was path:N``, ``formerly``/``previously`` likewise, and ``<path>:N at <sha>`` /
  ``at <sha> <path>:N``.

The row's own `snippet` field is checked too, for `wont_fix` and `not_reproduced`
rows (their code was left as it is): when the evidence cites the row's own file within
WINDOW of the row's recorded line, without a snippet of its own, the row's snippet must
appear within WINDOW of at least one such citation. A snippet written on the citation
supersedes the row's (the text may since have been edited by another row's fix). A `fixed`
row's snippet is the code that was changed, so it is not expected to be there.

Every mismatch is printed; exit 1 if there are any. Not part of `scripts/verify.sh`
for the same reason as `recheck_tool_rows.py`: it audits remediation evidence, not the
product. Run both at the end of every round, after the last code commit.

    .venv/bin/python .remediation/scripts/recheck_model_citations.py
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import sysconfig
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
LEDGER = REPO / ".remediation" / "ledger.jsonl"
CLOSED = ("wont_fix", "not_reproduced", "fixed")
WINDOW = 10
EXTENSIONS = (
    "py",
    "md",
    "sh",
    "ps1",
    "yml",
    "yaml",
    "toml",
    "service",
    "ts",
    "tsx",
    "js",
    "mjs",
    "json",
    "jsonl",
    "ini",
    "cfg",
    "txt",
)
_EXT = "|".join(EXTENSIONS)

_SHA = r"[0-9a-f]{7,40}"
_PATH = rf"(?:[\w.-]+/)*[\w.-]+\.(?:{_EXT})"
_HISTORY = re.compile(
    rf"scanned at {_SHA} \S+?:\d+(?:-\d+)?(?: in [\w.<>]+\(\))?"
    rf"|\b(?:recorded|was|formerly|previously)(?: at)? (?:{_PATH})?:\d+(?:-\d+)?"
    rf"|\bat {_SHA} {_PATH}:\d+(?:-\d+)?"
    rf"|{_PATH}:\d+(?:-\d+)? at {_SHA}\b"
)
# A path token, optionally with a line or range. Not part of a URL, host or larger word.
_NAMED = re.compile(rf"(?<![\w./:@-])({_PATH})(?::(\d+)(?:-(\d+))?)?(?![\w-])")
_BARE = re.compile(r"(?:\(|\bat |\bnow |, |\band )(:)(\d+)(?:-(\d+))?(?![\d:%\w]|\.\d)")
_AFTER = re.compile(r"\s*\(?`([^`]+)`")
_BEFORE = re.compile(r"`([^`]+)`\s*\($")


@dataclass(frozen=True)
class Citation:
    name: str  # as written
    start: int
    end: int
    snippet: str | None


def citations(evidence: str) -> list[Citation]:
    """The citations in `evidence`, in order, per the grammar in the docstring."""
    text = _HISTORY.sub(lambda m: " " * len(m.group(0)), evidence)
    events: list[tuple[int, str, str | None, int | None, int | None, int]] = []
    for m in _NAMED.finditer(text):
        a = int(m.group(2)) if m.group(2) else None
        b = int(m.group(3)) if m.group(3) else a
        events.append((m.start(), "named", m.group(1), a, b, m.end()))
    for m in _BARE.finditer(text):
        a = int(m.group(2))
        b = int(m.group(3)) if m.group(3) else a
        events.append((m.start(2), "bare", None, a, b, m.end()))
    events.sort(key=lambda e: e[0])
    out: list[Citation] = []
    last: str | None = None
    for pos, kind, name, a, b, end in events:
        if kind == "named":
            last = name
        if a is None or b is None:
            continue
        target = name if kind == "named" else last
        if target is None:
            continue
        snippet = None
        after = _AFTER.match(text, end)
        if after:
            snippet = after.group(1)
        else:
            before = _BEFORE.search(text[:pos])
            if before:
                snippet = before.group(1)
        out.append(Citation(target, a, b, snippet))
    return out


def _norm(s: str) -> str:
    return " ".join(s.split())


def matches(snippet: str, text: str) -> bool:
    """`snippet` occurs in `text`, whitespace-insensitively; `...` elides anything."""
    parts = [re.escape(_norm(p)) for p in re.split(r"\.\.\.|\u2026", snippet)]
    return re.search(r".*?".join(p for p in parts if p), _norm(text)) is not None


def tracked_files(repo: Path = REPO) -> list[str]:
    proc = subprocess.run(
        ["git", "ls-files", "-z"], cwd=repo, capture_output=True, timeout=60, check=True
    )
    return [p for p in proc.stdout.decode("utf-8").split("\0") if p]


def candidates(name: str, files: list[str], repo: Path) -> list[str]:
    """Files the written name can mean: the repo path, else every tracked file ending in
    it, else (for a library citation such as ``starlette/middleware/cors.py``) the file
    in the interpreter's site-packages."""
    if (repo / name).is_file():
        return [name]
    hits = [f for f in files if f == name or f.endswith("/" + name)]
    if hits:
        return hits
    lib = Path(sysconfig.get_paths()["purelib"]) / name
    return [str(lib)] if "/" in name and lib.is_file() else []


def _shared(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a.split("/"), b.split("/"), strict=False):
        if x != y:
            break
        n += 1
    return n


def check_rows(
    rows: Iterable[dict[str, Any]],
    files: list[str] | None = None,
    repo: Path = REPO,
) -> tuple[int, int, list[str]]:
    """Return (rows checked, citations checked, mismatch messages)."""
    if files is None:
        files = tracked_files(repo)
    cache: dict[str, list[str]] = {}

    def lines(path: str) -> list[str]:
        if path not in cache:
            # An absolute (site-packages) path survives the join unchanged.
            cache[path] = (repo / path).read_text(encoding="utf-8", errors="replace").splitlines()
        return cache[path]

    def near(path: str, a: int, b: int, snippet: str) -> bool:
        body = lines(path)
        lo, hi = max(0, a - 1 - WINDOW), min(len(body), b + WINDOW)
        return matches(snippet, " ".join(body[lo:hi]))

    n_rows = n_cites = 0
    problems: list[str] = []
    for r in rows:
        if r.get("lens") == "tool" or r.get("state") not in CLOSED or not r.get("fix_evidence"):
            continue
        n_rows += 1
        own = r.get("file") or ""
        tag = f"{r['id']} {r['state']} {own}"
        own_lines: list[tuple[int, int]] = []
        for c in citations(r["fix_evidence"]):
            n_cites += 1
            cited = f"{c.name}:{c.start}" + (f"-{c.end}" if c.end != c.start else "")
            cands = candidates(c.name, files, repo)
            if not cands:
                problems.append(f"{tag}: cites {cited}: no such file in the tree")
                continue
            fits = [p for p in cands if 1 <= c.start <= c.end <= len(lines(p))]
            if not fits:
                sizes = ", ".join(f"{p} has {len(lines(p))} lines" for p in cands[:3])
                problems.append(f"{tag}: cites {cited}: out of bounds ({sizes})")
                continue
            if c.snippet is not None:
                fits = [p for p in fits if near(p, c.start, c.end, c.snippet)]
                if not fits:
                    problems.append(
                        f"{tag}: cites {cited} with `{c.snippet}`, not within {WINDOW} lines of it"
                    )
                    continue
            # A partial name ("runtime.py") may mean several files. The citation holds
            # if it holds in one of them; prefer the row's own package to decide which.
            best = max(_shared(p, own) for p in fits)
            top = [p for p in fits if _shared(p, own) == best]
            if own in top and c.snippet is None:
                own_lines.append((c.start, c.end))
        snip = r.get("snippet")
        at_row = r.get("line")
        if isinstance(at_row, int):
            own_lines = [(a, b) for a, b in own_lines if a - WINDOW <= at_row <= b + WINDOW]
        else:
            own_lines = []
        if (
            r["state"] != "fixed"
            and snip
            and _norm(snip)
            and own_lines
            and not any(near(own, a, b, snip) for a, b in own_lines)
        ):
            at = ", ".join(f":{a}" if a == b else f":{a}-{b}" for a, b in own_lines)
            problems.append(
                f"{tag}: the row's snippet `{_norm(snip)[:60]}` is not within {WINDOW} "
                f"lines of its own-file citation(s) {at}"
            )
    return n_rows, n_cites, problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    args = ap.parse_args(argv)
    rows = [json.loads(ln) for ln in args.ledger.read_text(encoding="utf-8").splitlines() if ln]
    n_rows, n_cites, problems = check_rows(rows)
    for p in problems:
        print(f"MISMATCH {p}")
    print(
        f"checked {n_cites} citations in {n_rows} closed model rows: {len(problems)} mismatch(es)"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
