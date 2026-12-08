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

**Rows appended after the marker are strict.** Every fixes.jsonl row from line
STRICT_FROM_LINE on (the file had STRICT_FROM_LINE - 1 lines when this was added,
2026-11-26, after a round cited control.py:19 for code at :20 and only bounds were
checked) must carry a snippet on every citation, and the snippet must appear within
STRICT_WINDOW lines of it. A tool-row citation may put its function between the line
and the snippet: ``path.py:N in func() (`snippet`)``. Older rows stay as above: a
citation without a snippet is bounds-checked only.

**Each strict row is checked against the tree it was written about**, the commit that
appended its line to fixes.jsonl (``git blame``), and **the latest row per id is also
checked against the working tree**. So appending a re-cite fixes a moved line, and a
later row cannot hide an earlier wrong citation: that row is still checked at its own
commit. A row not yet committed is checked against the working tree only. Without
history (fixes.jsonl untracked, or no git), every strict row is checked against the
working tree, as before, and the summary says so. **A shallow clone is refused**
(exit 2): there blame credits every older line to the boundary commit, so the
per-commit check would quietly become a HEAD-only one.

**A citation out of the repo is external, not checkable.** A path that normalises to
outside the repo (``../website-PublicIntelligence/...``) is reported as external and
skipped, so the verdict is the same in a worktree as in the main checkout.

Every mismatch is printed; exit 1 if there are any. Not part of `scripts/verify.sh`
for the same reason as `recheck_tool_rows.py`: it audits remediation evidence, not the
product. Run both at the end of every round, after the last code commit.

    .venv/bin/python .remediation/scripts/recheck_model_citations.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import sysconfig
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
LEDGER = REPO / ".remediation" / "ledger.jsonl"
FIXES = REPO / ".remediation" / "fixes.jsonl"
# The first fixes.jsonl line (1-based) whose citations must all carry a snippet.
STRICT_FROM_LINE = 2659
STRICT_WINDOW = 3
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
_AFTER = re.compile(r"\s*(?:in [\w.<>]+\(\)\s*)?\(?`([^`]+)`")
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


def candidates(
    name: str, files: list[str], repo: Path, is_file: Callable[[str], bool] | None = None
) -> list[str]:
    """Files the written name can mean: the repo path, else every tracked file ending in
    it, else (for a library citation such as ``starlette/middleware/cors.py``) the file
    in the interpreter's site-packages. `is_file` answers for a revision other than
    the working tree."""
    if (is_file or (lambda n: (repo / n).is_file()))(name):
        return [name]
    hits = [f for f in files if f == name or f.endswith("/" + name)]
    if hits:
        return hits
    lib = Path(sysconfig.get_paths()["purelib"]) / name
    return [str(lib)] if "/" in name and lib.is_file() else []


def external(name: str) -> bool:
    """The written path leaves the repo, so this tree cannot check it. Decided on the
    text alone, so a worktree and the main checkout agree."""
    return name.startswith("/") or os.path.normpath(name).split(os.sep)[0] == ".."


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
    n_rows, n_cites, problems, _ = check_rows_external(rows, files, repo)
    return n_rows, n_cites, problems


def check_rows_external(
    rows: Iterable[dict[str, Any]],
    files: list[str] | None = None,
    repo: Path = REPO,
) -> tuple[int, int, list[str], list[str]]:
    """Return (rows checked, citations checked, mismatch messages, external citations)."""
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
    outside: list[str] = []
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
            if external(c.name):
                outside.append(cited)
                continue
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
    return n_rows, n_cites, problems, outside


class _Tree:
    """The files of one revision (None: the working tree) and their lines."""

    def __init__(self, repo: Path, rev: str | None, files: list[str] | None = None) -> None:
        self.repo, self.rev = repo, rev
        if files is None:
            files = tracked_files(repo) if rev is None else _files_at(repo, rev)
        self.files = files
        self._set = set(files)
        self._cache: dict[str, list[str]] = {}

    def is_file(self, name: str) -> bool:
        return (self.repo / name).is_file() if self.rev is None else name in self._set

    def lines(self, path: str) -> list[str]:
        if path not in self._cache:
            if self.rev is None or Path(path).is_absolute():
                text = (self.repo / path).read_text(encoding="utf-8", errors="replace")
            else:
                text = _git(self.repo, "show", f"{self.rev}:{path}").decode("utf-8", "replace")
            self._cache[path] = text.splitlines()
        return self._cache[path]


def _git(repo: Path, *args: str) -> bytes:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, timeout=60, check=True)
    return proc.stdout


def _files_at(repo: Path, rev: str) -> list[str]:
    out = _git(repo, "ls-tree", "-r", "-z", "--name-only", rev).decode("utf-8")
    return [p for p in out.split("\0") if p]


def is_shallow(repo: Path) -> bool:
    """Whether `repo` is a shallow clone. On one, `git blame` credits every line older
    than the boundary to the boundary commit, so "the commit that appended it" is HEAD
    for most rows, and a per-commit check would silently become a HEAD-only one."""
    try:
        out = _git(repo, "rev-parse", "--is-shallow-repository").decode("utf-8").strip()
    except (OSError, subprocess.CalledProcessError):
        return False  # not a git repo: appended_at reports "no history" for that
    return out == "true"


def appended_at(fixes_path: Path, repo: Path = REPO) -> dict[int, str | None] | None:
    """fixes.jsonl line (1-based) -> the commit that appended it, None if uncommitted.
    None overall when the file has no history here (untracked, or not a git repo)."""
    try:
        rel = fixes_path.resolve().relative_to(repo.resolve())
        out = _git(repo, "blame", "--porcelain", "--", str(rel)).decode("utf-8", "replace")
    except (ValueError, OSError, subprocess.CalledProcessError):
        return None
    revs: dict[int, str | None] = {}
    for m in re.finditer(r"^([0-9a-f]{40}) \d+ (\d+)", out, re.M):
        sha = m.group(1)
        revs[int(m.group(2))] = None if set(sha) == {"0"} else sha
    return revs


def check_new_fixes(
    fixes: Iterable[dict[str, Any]],
    files: list[str] | None = None,
    repo: Path = REPO,
    start: int = 1,
    revs: dict[int, str | None] | None = None,
) -> list[str]:
    """Mismatches in fixes.jsonl rows that are strict: every citation needs a snippet
    within STRICT_WINDOW lines. `start` is the fixes.jsonl line of the first row.

    With `revs` (fixes.jsonl line -> appending commit, see appended_at), each row is
    checked at its own commit, and the latest row per id also at the working tree.
    Without it, every row is checked at the working tree."""
    fixes = list(fixes)
    head = _Tree(repo, None, files)
    trees: dict[str | None, _Tree] = {None: head}
    latest = {fix["id"]: n for n, fix in enumerate(fixes, start)}
    problems: list[str] = []
    for n, fix in enumerate(fixes, start):
        if revs is None:
            plan: list[str | None] = [None]
        else:
            plan = [revs.get(n)]
            if latest[fix["id"]] == n and plan[0] is not None:
                plan.append(None)
        for rev in plan:
            if rev not in trees:
                trees[rev] = _Tree(repo, rev)
            at = (
                ""
                if revs is None
                else (" at the working tree" if rev is None else f" at {rev[:8]}")
            )
            problems += _check_fix(fix, f"fixes.jsonl:{n} {fix['id']}{at}", trees[rev])
    return problems


def _check_fix(fix: dict[str, Any], tag: str, tree: _Tree) -> list[str]:
    files, lines = tree.files, tree.lines
    problems: list[str] = []
    for c in citations(fix.get("evidence", "")):
        cited = f"{c.name}:{c.start}" + (f"-{c.end}" if c.end != c.start else "")
        if external(c.name):
            continue
        if c.snippet is None:
            problems.append(f"{tag}: cites {cited} with no snippet")
            continue
        cands = candidates(c.name, files, tree.repo, tree.is_file)
        if not cands:
            problems.append(f"{tag}: cites {cited}: no such file in the tree")
            continue
        fits = [p for p in cands if 1 <= c.start <= c.end <= len(lines(p))]
        if not fits:
            problems.append(f"{tag}: cites {cited}: out of bounds")
            continue
        snip = c.snippet

        def near(p: str, a: int = c.start, b: int = c.end, s: str = snip) -> bool:
            body = lines(p)
            lo, hi = max(0, a - 1 - STRICT_WINDOW), min(len(body), b + STRICT_WINDOW)
            return matches(s, " ".join(body[lo:hi]))

        if not any(near(p) for p in fits):
            problems.append(
                f"{tag}: cites {cited} with `{snip}`, not within {STRICT_WINDOW} lines of it"
            )
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    ap.add_argument("--fixes", type=Path, default=FIXES)
    args = ap.parse_args(argv)
    rows = [json.loads(ln) for ln in args.ledger.read_text(encoding="utf-8").splitlines() if ln]
    files = tracked_files(REPO)
    n_rows, n_cites, problems, outside = check_rows_external(rows, files=files, repo=REPO)
    fixes = [json.loads(ln) for ln in args.fixes.read_text(encoding="utf-8").splitlines()]
    new = fixes[STRICT_FROM_LINE - 1 :]
    if is_shallow(REPO):
        # Fail closed: the per-commit check cannot be done here, and a HEAD-only pass
        # would read as one. A wrong-when-written row can pass at HEAD.
        print(
            f"refusing: {REPO} is a shallow clone, so git blame cannot say which commit "
            "appended each fixes.jsonl row, and the per-commit citation check cannot "
            "run. Fetch the full history (git fetch --unshallow) and re-run.",
            file=sys.stderr,
        )
        return 2
    revs = appended_at(args.fixes, REPO)
    problems += check_new_fixes(new, files=files, repo=REPO, start=STRICT_FROM_LINE, revs=revs)
    ids = {fix["id"] for fix in new}
    for p in problems:
        print(f"MISMATCH {p}")
    for x in outside:
        print(f"EXTERNAL {x}: outside the repo, not checkable, skipped")
    print(
        f"checked {n_cites} citations in {n_rows} closed model rows, and {len(new)} "
        f"strict fixes.jsonl rows from line {STRICT_FROM_LINE} ("
        + (
            f"each at the commit that appended it, the latest of each of {len(ids)} ids "
            "also at the working tree"
            if revs is not None
            else "no fixes.jsonl history: all at the working tree"
        )
        + f"): {len(outside)} external, {len(problems)} mismatch(es)"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
