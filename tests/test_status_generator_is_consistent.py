"""scripts/generate_status.py reports one moment, one repo, and fails when it saw nothing.

- M-7b821a10e8: the verdict took the FIRST run whose headSha matched HEAD, so with a
  failing and a passing run on one commit (two workflows, or push + pull_request) the
  answer depended on list order.
- M-f754daeab6: `gh run list` ran with no `--repo`, so gh chose the repository itself
  (GH_REPO, or the upstream parent in a fork).
- M-27a032ee5d: the exit code of `git remote get-url origin` was discarded, and its
  error text became the remote shown in STATUS.md.
- M-7811202a65: ruff's version was read through `.venv/bin/python` even when that did
  not exist, and an error message could be printed as the version.
- M-57ca1330c0: the commit and CI signals were sampled after every suite had run, so
  STATUS.md could pair results with a commit made while they ran.
- M-ae7d1f1d0d: exit 0 when no suite ran at all.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
HEAD = "a" * 40


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "generate_status_consistent", REPO_ROOT / "scripts" / "generate_status.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gs = _load()


@pytest.mark.parametrize(
    "runs",
    [
        [{"headSha": HEAD, "conclusion": "success"}, {"headSha": HEAD, "conclusion": "failure"}],
        [{"headSha": HEAD, "conclusion": "failure"}, {"headSha": HEAD, "conclusion": "success"}],
    ],
)
def test_one_failing_run_for_head_fails_whatever_the_order(runs: list[dict[str, str]]) -> None:
    status, _ = gs._runs_verdict(runs, HEAD)
    assert status == "FAIL"


def test_an_unfinished_run_beside_a_green_one_is_not_a_pass() -> None:
    runs = [{"headSha": HEAD, "conclusion": "success"}, {"headSha": HEAD, "conclusion": ""}]
    status, _ = gs._runs_verdict(runs, HEAD)
    assert status == "UNVERIFIED"


def test_gh_is_asked_about_origin_not_whatever_it_infers(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **_: Any) -> tuple[int, str]:
        seen.append(cmd)
        if cmd[:3] == ["gh", "run", "list"]:
            return 0, json.dumps([{"headSha": HEAD, "conclusion": "success"}])
        if cmd[:3] == ["git", "remote", "get-url"]:
            return 0, "git@github.com:Owner/Repo.git"
        if cmd[:2] == ["git", "rev-parse"]:
            return 0, HEAD
        if cmd[:2] == ["git", "remote"]:
            return 0, "origin\tgit@github.com:Owner/Repo.git (fetch)"
        return 0, ""

    monkeypatch.setattr(gs, "run", fake_run)
    monkeypatch.setattr(gs.shutil, "which", lambda _: "/usr/bin/gh")
    gs.ci_signal()
    (gh,) = [c for c in seen if c[:3] == ["gh", "run", "list"]]
    assert "--repo" in gh and gh[gh.index("--repo") + 1] == "Owner/Repo", gh


def test_a_failed_remote_lookup_is_not_shown_as_the_remote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(cmd: list[str], **_: Any) -> tuple[int, str]:
        if cmd[:3] == ["git", "remote", "get-url"]:
            return 2, "error: No such remote 'origin'"
        if cmd[0] == "git":
            return 0, "main"
        return 127, "command not found"

    monkeypatch.setattr(gs, "run", fake_run)
    facts = "\n".join(gs.repo_facts_section())
    assert "No such remote" not in facts
    assert "**NONE**" in facts


def test_ruff_is_not_reported_from_a_missing_interpreter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fake_run(cmd: list[str], **_: Any) -> tuple[int, str]:
        if "ruff" in cmd:
            return 127, f"command not found: {cmd[0]}"
        return 0, ""

    monkeypatch.setattr(gs, "run", fake_run)
    monkeypatch.setattr(gs, "ROOT", tmp_path)  # no .venv here
    facts = "\n".join(gs.repo_facts_section())
    assert "command not found" not in facts


def _ruff_lines(facts: list[str]) -> list[str]:
    return [line for line in facts if line.startswith("- **ruff:**")]


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for python")
def test_an_interpreter_that_prints_an_error_is_not_a_ruff_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The interpreter EXISTS and answers, with an error and a non-zero exit.

    Run through the real `run()`, so only the exit-code check can keep the error text
    out of STATUS.md. The test above cannot see that check: its interpreter is missing,
    so the existence check already stops it.
    """
    bin_dir = tmp_path / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    python = bin_dir / "python"
    python.write_text(
        '#!/bin/sh\necho "/x/python: No module named ruff" >&2\nexit 1\n', encoding="utf-8"
    )
    python.chmod(0o755)
    monkeypatch.setattr(gs, "ROOT", tmp_path)
    assert _ruff_lines(gs.repo_facts_section()) == []


def test_a_missing_interpreter_is_never_asked_for_a_ruff_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No `.venv/bin/python`, and a `run()` that would answer with a clean version.

    Something else on the machine answering (a stub, a different python) must not be
    reported as this venv's pinned ruff. Only the existence check stops it here; the
    exit-code check sees 0 and cannot.
    """
    asked: list[list[str]] = []

    def fake_run(cmd: list[str], **_: Any) -> tuple[int, str]:
        if "ruff" in cmd:
            asked.append(cmd)
            return 0, "ruff 0.0.0-from-somewhere-else"
        return 0, ""

    monkeypatch.setattr(gs, "run", fake_run)
    monkeypatch.setattr(gs, "ROOT", tmp_path)  # no .venv here
    assert _ruff_lines(gs.repo_facts_section()) == []
    assert asked == []


def test_signals_are_sampled_before_the_suites_run(monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []

    def suite(*_: Any) -> Any:
        order.append("suite")
        return gs.SuiteResult("s", "PASS", 1)

    def git() -> dict[str, str]:
        order.append("git")
        return {}

    def ci() -> tuple[str, str]:
        order.append("ci")
        return "NONE", "x"

    monkeypatch.setattr(gs, "SUITES", [("s", Path("p"), Path("t"))])
    monkeypatch.setattr(gs, "run_suite", suite)
    monkeypatch.setattr(gs, "git_signals", git)
    monkeypatch.setattr(gs, "ci_signal", ci)
    monkeypatch.setattr(gs, "render", lambda *a, **k: "")
    monkeypatch.setattr(sys, "argv", ["generate_status.py", "--stdout"])
    gs.main()
    assert order.index("git") < order.index("suite"), order
    assert order.index("ci") < order.index("suite"), order


@pytest.mark.parametrize(("statuses", "code"), [(["NOT RUN"], 2), (["PASS", "NOT RUN"], 2)])
def test_a_run_that_did_not_run_everything_does_not_exit_zero(
    monkeypatch: pytest.MonkeyPatch, statuses: list[str], code: int
) -> None:
    results = iter([gs.SuiteResult(f"s{i}", s) for i, s in enumerate(statuses)])
    monkeypatch.setattr(
        gs, "SUITES", [(f"s{i}", Path("p"), Path("t")) for i in range(len(statuses))]
    )
    monkeypatch.setattr(gs, "run_suite", lambda *a: next(results))
    monkeypatch.setattr(gs, "git_signals", dict)
    monkeypatch.setattr(gs, "ci_signal", lambda: ("NONE", "x"))
    monkeypatch.setattr(gs, "render", lambda *a, **k: "")
    monkeypatch.setattr(sys, "argv", ["generate_status.py", "--stdout"])
    assert gs.main() == code
