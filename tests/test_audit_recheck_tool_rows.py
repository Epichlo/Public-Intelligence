"""`.remediation/scripts/recheck_tool_rows.py` catches tool-row evidence gone stale.

Three verifier rounds in a row found closed tool rows whose evidence no longer held: a
`wont_fix` claiming ruff "still reports" a code it had stopped reporting, and line
numbers pointing at code that had moved. These tests pin each judgement, and run the
real tools once each. A runner that silently returned no hits would make every
`fixed` row look confirmed.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = (
    Path(__file__).resolve().parent.parent / ".remediation" / "scripts" / "recheck_tool_rows.py"
)

SOURCE = """\
def start():
    try:
        go()
    except Exception:
        log()


def stop():
    try:
        go()
    except Exception:
        log()
"""


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_recheck_tool_rows", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # @dataclass resolves its module through sys.modules while the class is built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


R = _load()


def _row(state: str, evidence: str, line: int = 4, rid: str = "T-1") -> dict[str, Any]:
    return {
        "id": rid,
        "lens": "tool",
        "source": "tool:ruff",
        "tool_code": "BLE001",
        "file": "m.py",
        "line": line,
        "state": state,
        "fix_evidence": evidence,
    }


def _check(tmp_path: Path, rows: list[dict[str, Any]], hits: list[int]) -> list[str]:
    (tmp_path / "m.py").write_text(SOURCE, encoding="utf-8")
    _, problems = R.check_rows(rows, tool=lambda *_: hits, base=lambda _f: SOURCE, repo=tmp_path)
    return list(problems)


def test_a_wont_fix_the_tool_no_longer_reports_is_a_mismatch(tmp_path: Path) -> None:
    problems = _check(tmp_path, [_row("wont_fix", "still reports BLE001 at m.py:4")], [])
    assert len(problems) == 1
    assert "no longer reports" in problems[0]


def test_a_stale_line_is_a_mismatch_and_the_current_one_is_not(tmp_path: Path) -> None:
    stale = _check(tmp_path, [_row("wont_fix", "still reports BLE001 at m.py:3")], [4, 11])
    assert len(stale) == 1
    assert "cites :3, not a current hit" in stale[0]
    assert _check(tmp_path, [_row("wont_fix", "still reports BLE001 at m.py:4")], [4, 11]) == []


def test_a_hit_in_another_function_is_a_mismatch(tmp_path: Path) -> None:
    # Scanned in start() (line 4); :11 is a real hit, but it is stop()'s.
    problems = _check(tmp_path, [_row("wont_fix", "still reports at m.py:11")], [4, 11])
    assert len(problems) == 1
    assert "a hit in stop(), not in start()" in problems[0]


def test_evidence_may_name_the_function_a_hit_moved_into(tmp_path: Path) -> None:
    evidence = "now reported at the helper it moved into, m.py:11 in stop()"
    assert _check(tmp_path, [_row("wont_fix", evidence)], [11]) == []


def test_a_wont_fix_that_cites_no_line_is_a_mismatch(tmp_path: Path) -> None:
    problems = _check(tmp_path, [_row("wont_fix", "still reports it; deliberate")], [4])
    assert len(problems) == 1
    assert "cites no current line" in problems[0]


def test_a_not_reproduced_row_still_reported_in_its_function_is_a_mismatch(
    tmp_path: Path,
) -> None:
    problems = _check(tmp_path, [_row("not_reproduced", "no BLE001 any more")], [4])
    assert len(problems) == 1
    assert "still reports BLE001 at [4] in start()" in problems[0]
    # A hit elsewhere in the file is not this row's.
    assert _check(tmp_path, [_row("fixed", "gone")], [11]) == []


def test_a_hit_a_wont_fix_row_cites_is_not_held_against_a_fixed_row(tmp_path: Path) -> None:
    rows = [
        _row("fixed", "the old site is gone", rid="T-1"),
        _row("wont_fix", "still reports BLE001 at m.py:4 in start()", rid="T-2"),
    ]
    assert _check(tmp_path, rows, [4]) == []


def test_history_and_ranges_are_not_citations() -> None:
    evidence = (
        "scanned at 677bc94 pkg/m.py:113 in start(); that site is now pkg/m.py:114 in "
        "start() (row recorded :113), documented at :54-58 and m.py:136-147; "
        "also at [7, 9] and (now :12)"
    )
    cited = [(c.line, c.function) for c in R.citations(evidence, "pkg/m.py")]
    assert cited == [(114, "start"), (7, None), (9, None), (12, None)]


def test_another_file_s_lines_are_not_citations() -> None:
    assert R.citations("see other.py:40 and xm.py:41", "pkg/m.py") == []


@pytest.mark.parametrize(
    ("source", "code", "text", "line"),
    [
        ("tool:ruff", "BLE001", SOURCE, 4),
        ("tool:bandit", "B110", "try:\n    x = 1\nexcept Exception:\n    pass\n", 3),
        (
            "tool:mypy-strict",
            "no-untyped-def",
            "def f(x):\n    return x\n",
            1,
        ),
    ],
)
def test_the_real_tools_report_what_they_find(
    tmp_path: Path, source: str, code: str, text: str, line: int
) -> None:
    target = tmp_path / "probe.py"
    target.write_text(text, encoding="utf-8")
    assert line in R.run_tool(source, str(target), code)
