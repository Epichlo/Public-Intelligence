"""Re-run the cited tool for every closed tool row and check its claim still holds.

Three rounds in a row, a verifier found tool-row evidence that had gone stale: a
`wont_fix` saying "ruff still reports BLE001 at :113" after a later fix had removed
the hit, and line numbers that pointed at code which had since moved. Nothing re-ran
the tool after the evidence was written, so every later commit could silently make
it false. This script is that re-run.

For every ledger row with `lens: tool` and state `wont_fix`, `not_reproduced` or
`fixed`, it runs the row's tool for the row's code on the row's file at the current
tree, then checks:

* `wont_fix` -- the tool still reports the code in the file (otherwise the row is
  `not_reproduced` now), and the evidence cites at least one current line.
* every line the `wont_fix` evidence cites is a current hit of that code, inside the
  same function: the function the evidence names (`file.py:85 in start()`), or else
  the function the row was scanned in at the baseline commit.
* `fixed` / `not_reproduced` -- the tool no longer reports the code in the function
  the row was scanned in, except at a line a `wont_fix` row of the same file and code
  cites (one hit belongs to one row).

Citations it reads from the evidence (everything else is prose and is ignored):
``<path ending in the file's name>:N`` optionally followed by `` in NAME()``,
``at [N, M]``, ``at :N``, ``now :N`` and ``(:N)``. Ranges (``:54-58``) are references
to code, not hits. ``scanned at <sha> <path>:N`` and ``recorded :N`` are history.

Every mismatch is printed; exit 1 if there are any, 2 if a tool could not run.

Not part of `scripts/verify.sh`, deliberately: ruff, bandit and mypy versions differ
between machines, so the same tree can give different hits. Run it at the end of
every remediation round, after the last code commit, and fix what it reports.

    .venv/bin/python .remediation/scripts/recheck_tool_rows.py
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
LEDGER = REPO / ".remediation" / "ledger.jsonl"
BASELINE = "677bc94"
CLOSED = ("wont_fix", "not_reproduced", "fixed")
MODULE = "<module>"
TOOLS = ("tool:ruff", "tool:bandit", "tool:mypy-strict")


class ToolError(RuntimeError):
    """The tool could not be run, so nothing can be said about the row."""


@dataclass(frozen=True)
class Citation:
    line: int
    function: str | None  # named in the evidence, else None


# ---------------------------------------------------------------- source structure


def scope_at(source: str, line: int) -> str:
    """Name of the innermost function or class containing `line`, or MODULE."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return MODULE
    best = MODULE
    best_span: int | None = None
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        end = node.end_lineno or node.lineno
        if start <= line <= end and (best_span is None or end - start < best_span):
            best, best_span = node.name, end - start
    return best


# ---------------------------------------------------------------- evidence citations

_HISTORY = re.compile(
    r"scanned at [0-9a-f]{7,40} \S+?:\d+(?: in [\w.<>]+\(\))?"
    r"|recorded :\d+"
)
_LIST = re.compile(r"\bat \[(\d+(?:, \d+)*)\]")
_BARE = re.compile(r"(?:\bat |\bnow |\()(:)(\d+)(?![-\d,])")


def citations(evidence: str, file: str) -> list[Citation]:
    """Lines the evidence cites for `file`, in order, per the grammar in the docstring."""
    text = _HISTORY.sub(" ", evidence)
    name = re.escape(Path(file).name)
    path_cite = re.compile(
        rf"(?<![\w.-])(?:[\w.-]*/)*{name}:(\d+)(?![-\d])(?:\s+in\s+([\w<>]+)\(\))?"
    )
    found: list[tuple[int, Citation]] = []
    for m in path_cite.finditer(text):
        found.append((m.start(), Citation(int(m.group(1)), m.group(2))))
    for m in _LIST.finditer(text):
        for n in m.group(1).split(", "):
            found.append((m.start(), Citation(int(n), None)))
    for m in _BARE.finditer(text):
        found.append((m.start(), Citation(int(m.group(2)), None)))
    found.sort(key=lambda p: p[0])
    return [c for _, c in found]


# ---------------------------------------------------------------- running the tools


def _run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv, cwd=REPO, capture_output=True, text=True, timeout=300, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"{argv[2]}: {exc}") from exc


def run_tool(source: str, file: str, code: str) -> list[int]:
    """Lines at which the tool reports `code` in `file` right now."""
    py = sys.executable
    if source == "tool:ruff":
        argv = [py, "-m", "ruff", "check", "--isolated", "--preview", "--no-cache"]
        argv += ["--select", code, "--output-format", "json", file]
        proc = _run(argv)
        if proc.returncode not in (0, 1):
            raise ToolError(f"ruff exit {proc.returncode}: {proc.stderr.strip()[:300]}")
        hits = json.loads(proc.stdout or "[]")
        return sorted(h["location"]["row"] for h in hits if h.get("code") == code)
    if source == "tool:bandit":
        proc = _run([py, "-m", "bandit", "-q", "-f", "json", file])
        if proc.returncode not in (0, 1):
            raise ToolError(f"bandit exit {proc.returncode}: {proc.stderr.strip()[:300]}")
        results = json.loads(proc.stdout)["results"]
        return sorted(r["line_number"] for r in results if r["test_id"] == code)
    if source == "tool:mypy-strict":
        with tempfile.TemporaryDirectory() as cache:
            argv = [py, "-m", "mypy", "--strict", "--no-error-summary", "--show-error-codes"]
            argv += ["--no-pretty", "--hide-error-context", "--cache-dir", cache, file]
            proc = _run(argv)
        if proc.returncode not in (0, 1):
            raise ToolError(f"mypy exit {proc.returncode}: {proc.stderr.strip()[:300]}")
        pat = re.compile(rf"^{re.escape(file)}:(\d+): error: .*\[{re.escape(code)}\]$")
        return sorted(int(m.group(1)) for ln in proc.stdout.splitlines() if (m := pat.match(ln)))
    raise ToolError(f"no runner for {source}")


def baseline_source(file: str) -> str | None:
    proc = subprocess.run(
        ["git", "show", f"{BASELINE}:{file}"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else None


# ---------------------------------------------------------------- judging


def check_rows(
    rows: Iterable[dict[str, Any]],
    tool: Callable[[str, str, str], list[int]] = run_tool,
    base: Callable[[str], str | None] = baseline_source,
    repo: Path = REPO,
) -> tuple[int, list[str]]:
    """Return (rows checked, mismatch messages)."""
    closed = [
        r
        for r in rows
        if r.get("lens") == "tool" and r.get("state") in CLOSED and r.get("source") in TOOLS
    ]
    hits_cache: dict[tuple[str, str, str], list[int]] = {}
    current_cache: dict[str, str | None] = {}
    problems: list[str] = []

    def current(file: str) -> str | None:
        if file not in current_cache:
            p = repo / file
            current_cache[file] = p.read_text(encoding="utf-8") if p.is_file() else None
        return current_cache[file]

    def hits(r: dict[str, Any]) -> list[int]:
        key = (r["source"], r["file"], r["tool_code"])
        if key not in hits_cache:
            hits_cache[key] = tool(*key) if current(r["file"]) is not None else []
        return hits_cache[key]

    def site(r: dict[str, Any]) -> str | None:
        src = base(r["file"])
        return None if src is None or not r.get("line") else scope_at(src, int(r["line"]))

    # Lines that wont_fix rows claim, per (source, file, code).
    owned: dict[tuple[str, str, str], set[int]] = {}
    for r in closed:
        if r["state"] == "wont_fix" and r.get("file"):
            key = (r["source"], r["file"], r["tool_code"])
            cited = citations(r.get("fix_evidence", ""), r["file"])
            owned.setdefault(key, set()).update(c.line for c in cited)

    for r in closed:
        tag = f"{r['id']} {r['tool_code']} {r['state']} {r.get('file')}"
        if not r.get("file"):
            problems.append(f"{tag}: row names no file, so its claim cannot be re-checked")
            continue
        src = current(r["file"])
        now = hits(r)
        where = site(r)
        if r["state"] == "wont_fix":
            if not now:
                problems.append(
                    f"{tag}: tool no longer reports {r['tool_code']} in this file "
                    f"-> not_reproduced, not wont_fix"
                )
                continue
            cited = citations(r.get("fix_evidence", ""), r["file"])
            if not cited:
                problems.append(f"{tag}: evidence cites no current line; hits now at {now}")
                continue
            for c in cited:
                fn = c.function or where
                got = scope_at(src, c.line) if src is not None else None
                if c.line not in now:
                    in_fn = [n for n in now if src is not None and scope_at(src, n) == fn]
                    problems.append(
                        f"{tag}: cites :{c.line}, not a current hit; hits in {fn}() now at "
                        f"{in_fn or 'none'} (file: {now})"
                    )
                elif fn is not None and got != fn:
                    problems.append(
                        f"{tag}: cites :{c.line}, a hit in {got}(), not in {fn}() "
                        f"(the function the row is about)"
                    )
        else:
            owned_here = owned.get((r["source"], r["file"], r["tool_code"]), set())
            left = [
                n
                for n in now
                if n not in owned_here and (where is None or scope_at(src or "", n) == where)
            ]
            if left:
                problems.append(
                    f"{tag}: tool still reports {r['tool_code']} at {left} in {where or 'file'}(), "
                    f"which no wont_fix row cites"
                )
    return len(closed), problems


def _versions() -> str:
    out = []
    for mod in ("ruff", "bandit", "mypy"):
        proc = _run([sys.executable, "-m", mod, "--version"])
        out.append((proc.stdout or proc.stderr).strip().splitlines()[0])
    return "; ".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    args = ap.parse_args(argv)
    rows = [json.loads(ln) for ln in args.ledger.read_text(encoding="utf-8").splitlines() if ln]
    try:
        print(f"tools: {_versions()}")
        n, problems = check_rows(rows)
    except ToolError as exc:
        print(f"UNVERIFIED: a tool could not run: {exc}")
        return 2
    for p in problems:
        print(f"MISMATCH {p}")
    print(f"checked {n} closed tool rows: {len(problems)} mismatch(es)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
