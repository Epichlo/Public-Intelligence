"""`.remediation/scripts/recheck_model_citations.py` catches model-row citations gone stale.

M-cc24ce0056 cited install.ps1 :450 and :529-536 when the code was at :466 and
:545-552. Both were in bounds, so only a snippet recorded with the citation could show
the line was wrong. These tests pin each judgement on a small tree of their own.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / ".remediation"
    / "scripts"
    / "recheck_model_citations.py"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_recheck_model_citations", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


R = _load()

# install.ps1 with the daemon start at line 40 and filler around it.
PS1 = [f"# filler {n}" for n in range(1, 80)]
PS1[39] = "    -WorkingDirectory $NodeDir -WindowStyle Hidden -PassThru `"
DOC = [f"text {n}" for n in range(1, 30)]
DOC[9] = "Settings read env_file from the working directory."


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, list[str]]:
    (tmp_path / "install.ps1").write_text("\n".join(PS1) + "\n", encoding="utf-8")
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs" / "doc.md").write_text("\n".join(DOC) + "\n", encoding="utf-8")
    for pkg in ("node", "scheduler"):
        d = tmp_path / "packages" / pkg
        d.mkdir(parents=True)
        lines = 5 if pkg == "node" else 50
        (d / "main.py").write_text("x = 1\n" * lines, encoding="utf-8")
    files = [
        "install.ps1",
        "specs/doc.md",
        "packages/node/main.py",
        "packages/scheduler/main.py",
    ]
    return tmp_path, files


def _row(evidence: str, state: str = "wont_fix", **extra: Any) -> dict[str, Any]:
    row = {
        "id": "M-1",
        "lens": "contract",
        "state": state,
        "file": "specs/doc.md",
        "line": 10,
        "snippet": "Settings read env_file",
        "fix_evidence": evidence,
    }
    row.update(extra)
    return row


def _problems(tree: tuple[Path, list[str]], *rows: dict[str, Any]) -> list[str]:
    repo, files = tree
    _, _, problems = R.check_rows(rows, files=files, repo=repo)
    return list(problems)


def test_an_in_bounds_line_whose_snippet_moved_is_a_mismatch(tree: Any) -> None:
    # The M-cc24ce0056 shape: :30 exists, but the cited code is ten-plus lines away.
    stale = _row("install.ps1:25 `-WorkingDirectory $NodeDir` starts the daemon.")
    (problem,) = _problems(tree, stale)
    assert "install.ps1:25" in problem and "not within 10 lines" in problem
    assert _problems(tree, _row("install.ps1:40 `-WorkingDirectory $NodeDir` starts it.")) == []


def test_a_snippet_before_a_parenthesised_citation_is_checked(tree: Any) -> None:
    assert _problems(tree, _row("`-WorkingDirectory $NodeDir` (install.ps1:5)"))
    assert _problems(tree, _row("`-WorkingDirectory $NodeDir` (install.ps1:41)")) == []


def test_a_snippet_may_elide_with_dots(tree: Any) -> None:
    assert _problems(tree, _row("install.ps1:40 `-WorkingDirectory ... -PassThru`")) == []
    assert _problems(tree, _row("install.ps1:40 `-PassThru ... -WorkingDirectory`"))


def test_out_of_bounds_and_missing_files_are_mismatches(tree: Any) -> None:
    (oob,) = _problems(tree, _row("install.ps1:75-90 is the block."))
    assert "out of bounds" in oob
    (missing,) = _problems(tree, _row("See gone.py:3 for it."))
    assert "no such file" in missing
    assert _problems(tree, _row("install.ps1:0 is not a line."))


def test_a_bare_line_binds_to_the_file_last_named(tree: Any) -> None:
    # install.ps1 is named without a line, then cited bare.
    (problem,) = _problems(tree, _row("install.ps1 starts the daemon (:120) here."))
    assert "install.ps1:120" in problem
    assert _problems(tree, _row("install.ps1 starts the daemon (:40) here.")) == []
    assert _problems(tree, _row("install.ps1 starts it, at :50-55, and now :60.")) == []
    assert _problems(tree, _row("install.ps1 starts it at :99.")) != []


def test_history_is_not_checked(tree: Any) -> None:
    for text in (
        "install.ps1:40 (was :450).",
        "It was install.ps1:900 before.",
        "scanned at 677bc94 install.ps1:900 in start()",
        "install.ps1:900 at 677bc94 held it.",
        "recorded :900",
    ):
        assert _problems(tree, _row(text)) == [], text


def test_hosts_and_urls_are_not_citations(tree: Any) -> None:
    text = "http://localhost:8000/x, example.com:443, ::1%x, 127.0.0.1:8080, scheduler:8000"
    assert _problems(tree, _row(text)) == []


def test_the_rows_own_snippet_must_be_near_its_own_citation(tree: Any) -> None:
    assert _problems(tree, _row("specs/doc.md:10 is accurate.")) == []
    (problem,) = _problems(tree, _row("specs/doc.md:12 is accurate.", snippet="not in the doc"))
    assert "row's snippet" in problem
    # A fixed row's snippet is the code that changed; it is not expected to be there.
    fixed = _row("specs/doc.md:12 is fixed.", state="fixed", snippet="not in the doc")
    assert _problems(tree, fixed) == []
    # A snippet written on the citation supersedes the row's.
    superseded = _row("specs/doc.md:10 `env_file from the working`", snippet="not in the doc")
    assert _problems(tree, superseded) == []
    # A citation of the own file far from the row's line is about something else.
    assert _problems(tree, _row("specs/doc.md:25 is context.", snippet="not in the doc")) == []


def test_a_partial_name_holds_if_one_of_its_files_fits(tree: Any) -> None:
    # packages/node/main.py has 5 lines, packages/scheduler/main.py 50.
    assert _problems(tree, _row("main.py:30 builds the app.")) == []
    (problem,) = _problems(tree, _row("main.py:60 builds the app."))
    assert "out of bounds" in problem


def test_open_and_tool_rows_are_not_checked(tree: Any) -> None:
    assert _problems(tree, _row("gone.py:3", state="open")) == []
    assert _problems(tree, _row("gone.py:3", lens="tool")) == []


def test_main_reports_and_exits_nonzero_on_a_mismatch(
    tree: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, files = tree
    ledger = tmp_path / "ledger.jsonl"
    import json

    ledger.write_text(json.dumps(_row("install.ps1:900")) + "\n", encoding="utf-8")
    monkeypatch.setattr(R, "REPO", repo)
    monkeypatch.setattr(R, "tracked_files", lambda repo=repo: files)
    real = R.check_rows
    monkeypatch.setattr(R, "check_rows", lambda rows: real(rows, files=files, repo=repo))
    fixes = tmp_path / "fixes.jsonl"
    fixes.write_text("", encoding="utf-8")
    assert R.main(["--ledger", str(ledger), "--fixes", str(fixes)]) == 1
    out = capsys.readouterr().out
    assert "MISMATCH M-1" in out and "1 mismatch(es)" in out


def test_a_citation_out_of_the_repo_is_external_and_skipped(tree: Any, tmp_path: Path) -> None:
    # M-152da858a7 cites ../website-PublicIntelligence/...; whether that sibling exists
    # must not decide the verdict, or a worktree and the main checkout disagree.
    repo, files = tree
    text = "../website-PublicIntelligence/src/app/page.tsx:85 sends it."
    sibling = repo.parent / "website-PublicIntelligence" / "src" / "app"
    assert _problems(tree, _row(text)) == []
    sibling.mkdir(parents=True)
    (sibling / "page.tsx").write_text("x\n", encoding="utf-8")  # 1 line: :85 is out of bounds
    assert _problems(tree, _row(text)) == []
    _, _, problems, external = R.check_rows_external([_row(text)], files=files, repo=repo)
    assert problems == [] and external == ["../website-PublicIntelligence/src/app/page.tsx:85"]
    # Inside the repo after normalising is still checked.
    assert _problems(tree, _row("specs/../install.ps1:900 is gone."))


def _strict(tree: tuple[Path, list[str]], *evidence: str) -> list[str]:
    repo, files = tree
    fixes = [{"id": "M-1", "outcome": "wont_fix", "evidence": e} for e in evidence]
    return list(R.check_new_fixes(fixes, files=files, repo=repo))


def test_a_new_row_citation_without_a_snippet_fails(tree: Any) -> None:
    (problem,) = _strict(tree, "install.ps1:40 starts the daemon.")
    assert "install.ps1:40" in problem and "no snippet" in problem
    (bare,) = _strict(tree, "install.ps1 starts the daemon (:40).")
    assert "no snippet" in bare
    assert _strict(tree, "install.ps1:40 `-WorkingDirectory $NodeDir` starts it.") == []
    assert _strict(tree, "`-WorkingDirectory $NodeDir` (install.ps1:40)") == []
    # The tool-row shape: a function name between the citation and its snippet.
    assert _strict(tree, "install.ps1:40 in start() (`-WorkingDirectory $NodeDir`)") == []


def test_a_new_row_snippet_must_be_within_three_lines(tree: Any) -> None:
    assert _strict(tree, "install.ps1:43 `-WorkingDirectory $NodeDir`") == []
    (problem,) = _strict(tree, "install.ps1:44 `-WorkingDirectory $NodeDir`")
    assert "not within 3 lines" in problem
    assert _strict(tree, "install.ps1:37 `-WorkingDirectory $NodeDir`") == []
    assert _strict(tree, "install.ps1:36 `-WorkingDirectory $NodeDir`")
    # Missing file and out of bounds still fail; history and external are not checked.
    assert _strict(tree, "gone.py:3 `x`")
    assert _strict(tree, "install.ps1:900 `x`")
    assert _strict(tree, "install.ps1:40 `-WorkingDirectory` (was :450).") == []
    assert _strict(tree, "../elsewhere/page.tsx:85 sends it.") == []


def test_only_rows_after_the_marker_are_strict(
    tree: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    repo, files = tree
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("", encoding="utf-8")
    fixes = tmp_path / "fixes.jsonl"
    old = {"id": "M-0", "outcome": "wont_fix", "evidence": "install.ps1:40 old, bounds only."}
    new = {"id": "M-1", "outcome": "wont_fix", "evidence": "install.ps1:40 new, no snippet."}
    fixes.write_text(json.dumps(old) + "\n" + json.dumps(new) + "\n", encoding="utf-8")
    monkeypatch.setattr(R, "REPO", repo)
    monkeypatch.setattr(R, "tracked_files", lambda repo=repo: files)
    monkeypatch.setattr(R, "STRICT_FROM_LINE", 2)
    args = ["--ledger", str(ledger), "--fixes", str(fixes)]
    assert R.main(args) == 1
    out = capsys.readouterr().out
    assert "MISMATCH fixes.jsonl:2 M-1" in out and "M-0" not in out
    monkeypatch.setattr(R, "STRICT_FROM_LINE", 3)
    assert R.main(args) == 0


# --- superseded strict rows: each at its own commit, the latest also at HEAD ---


def _git(repo: Path, *args: str) -> None:
    import subprocess

    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        timeout=60,
    )


def _history(
    tmp_path: Path, steps: list[tuple[list[str], str]], monkeypatch: pytest.MonkeyPatch
) -> list[str]:
    """Commit each (code.py lines, appended fixes row evidence) in turn; run main()."""
    import json

    repo = tmp_path / "hist"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "ledger.jsonl").write_text("", encoding="utf-8")
    fixes = repo / "fixes.jsonl"
    fixes.write_text("", encoding="utf-8")
    for code, evidence in steps:
        (repo / "code.py").write_text("\n".join(code) + "\n", encoding="utf-8")
        row = {"id": "M-1", "outcome": "wont_fix", "evidence": evidence}
        with fixes.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "step")
    monkeypatch.setattr(R, "REPO", repo)
    monkeypatch.setattr(R, "STRICT_FROM_LINE", 1)
    problems: list[str] = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: problems.append(" ".join(map(str, a))))
    R.main(["--ledger", str(repo / "ledger.jsonl"), "--fixes", str(fixes)])
    return [p for p in problems if p.startswith("MISMATCH")]


TARGET = "token = read_secret()"


def _code(at: int) -> list[str]:
    body = [f"# filler {n}" for n in range(1, 30)]
    body[at - 1] = TARGET
    return body


def test_appending_a_re_cite_fixes_a_line_that_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Right when written at :5; the code then moved to :20 and a re-cite was appended.
    steps = [
        (_code(5), f"code.py:5 `{TARGET}` is a fixture."),
        (_code(20), f"code.py:20 `{TARGET}` is a fixture (re-cited)."),
    ]
    assert _history(tmp_path, steps, monkeypatch) == []


def test_a_later_row_cannot_hide_an_earlier_wrong_citation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Wrong when written (cites :5, code at :20). A later commit moved the code to :5,
    # so the first row now reads true at HEAD, and appended a right row: still wrong.
    steps = [
        (_code(20), f"code.py:5 `{TARGET}` is a fixture."),
        (_code(5), f"code.py:5 `{TARGET}` is a fixture (re-cited)."),
    ]
    (problem,) = _history(tmp_path, steps, monkeypatch)
    assert "fixes.jsonl:1 M-1 at " in problem and "not within 3 lines" in problem


def test_the_latest_row_is_also_checked_at_the_working_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Right when written; the code moved in the working tree after the commit.
    steps = [(_code(5), f"code.py:5 `{TARGET}` is a fixture.")]
    _history(tmp_path, steps, monkeypatch)
    (tmp_path / "hist" / "code.py").write_text("\n".join(_code(20)) + "\n", encoding="utf-8")
    problems: list[str] = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: problems.append(" ".join(map(str, a))))
    repo = tmp_path / "hist"
    R.main(["--ledger", str(repo / "ledger.jsonl"), "--fixes", str(repo / "fixes.jsonl")])
    (problem,) = [p for p in problems if p.startswith("MISMATCH")]
    assert "at the working tree" in problem


def test_a_shallow_clone_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """On a `--depth 1` clone `git blame` credits every line to the boundary commit.

    Every strict row would then be checked at HEAD only, while the summary still said
    "each at the commit that appended it". The history below has a row that was wrong
    when written and reads true at HEAD. The full clone reports it (the test above).
    The shallow clone cannot, so the checker must refuse rather than pass it.
    """
    import subprocess

    steps = [
        (_code(20), f"code.py:5 `{TARGET}` is a fixture."),
        (_code(5), f"code.py:5 `{TARGET}` is a fixture (re-cited)."),
    ]
    assert len(_history(tmp_path, steps, monkeypatch)) == 1, "full history sees it"
    monkeypatch.undo()

    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", (tmp_path / "hist").as_uri(), str(shallow)],
        check=True,
        capture_output=True,
        timeout=60,
    )
    monkeypatch.setattr(R, "REPO", shallow)
    monkeypatch.setattr(R, "STRICT_FROM_LINE", 1)
    code = R.main(
        ["--ledger", str(shallow / "ledger.jsonl"), "--fixes", str(shallow / "fixes.jsonl")]
    )
    captured = capsys.readouterr()
    assert code != 0
    assert "shallow" in captured.err
    assert "each at the commit that appended it" not in captured.out
