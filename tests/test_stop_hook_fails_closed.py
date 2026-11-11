"""The Stop hook allows a stop it cannot judge only when there is no repository.

A git timeout used to become `NotAGitRepositoryError`, which the hook treats as
"nothing to check" -- so a hung git waved through a session that changed code. Its
own git calls had no timeout and read a failure as an empty (clean) answer, and its
catch-all allowed on any exception. Each of those is simulated here, in process, so
the failure can be injected exactly where it happens.
"""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STOP_HOOK = REPO_ROOT / ".claude" / "hooks" / "require-proof-stop.py"

_REAL_RUN: Any = subprocess.run


def _load_hook() -> ModuleType:
    spec = importlib.util.spec_from_file_location("require_proof_stop_t", STOP_HOOK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = _load_hook()


def _git(repo: Path, *args: str) -> str:
    out = _REAL_RUN(["git", *args], cwd=str(repo), check=True, capture_output=True, text=True)
    return out.stdout.strip()


@pytest.fixture
def dirty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repo whose code changed after the last commit, with cwd inside it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    (repo / "code.py").write_text("x = 1\n", encoding="utf-8")
    (repo / ".gitignore").write_text("zones/\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
    (repo / "zones" / "verified").mkdir(parents=True)
    (repo / "code.py").write_text("x = 2\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    return repo


def _write_bundle(repo: Path, fingerprint: str | None = None) -> None:
    fp = sys.modules["state_fingerprint"]
    bundle = {
        "verdict": "pass",
        "commit": _git(repo, "rev-parse", "HEAD"),
        "state_fingerprint": fingerprint if fingerprint is not None else fp.compute(repo),
        "skipped": [],
        "steps": [{"step": "pytest", "result": "pass"}],
    }
    (repo / "zones" / "verified" / "latest.verified.json").write_text(json.dumps(bundle))


def _stop(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> str:
    """Run the hook's main() on a normal Stop payload; return the block reason or ''."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"stop_hook_active": False})))
    assert hook.main() == 0, "the hook signals via stdout JSON, not its exit code"
    out = capsys.readouterr().out.strip()
    if not out:
        return ""
    decision = json.loads(out)
    assert decision.get("decision") == "block", out
    return str(decision["reason"])


def _fake_git(
    monkeypatch: pytest.MonkeyPatch,
    matches: Any,
    *,
    timeout: bool = True,
    stderr: bytes = b"fatal: something went wrong",
) -> list[dict[str, object]]:
    """Make git calls whose argv satisfies `matches` hang or fail; others run for real."""
    seen: list[dict[str, object]] = []

    def run(cmd: list[str], *args: object, **kwargs: Any) -> object:
        if cmd and cmd[0] == "git" and matches(cmd[1:]):
            seen.append({"cmd": cmd, **kwargs})
            if timeout:
                raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout") or 0)
            text = bool(kwargs.get("text"))
            return subprocess.CompletedProcess(
                cmd, 128, "" if text else b"", stderr.decode() if text else stderr
            )
        return _REAL_RUN(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    return seen


def test_a_timeout_finding_the_repository_blocks(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_git(monkeypatch, lambda a: a[:2] == ["rev-parse", "--show-toplevel"])
    reason = _stop(monkeypatch, capsys)
    assert reason, "a hung git was read as 'not a repository' and the stop was allowed"
    assert "timed out" in reason


def test_a_git_error_finding_the_repository_blocks(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_git(
        monkeypatch,
        lambda a: a[:2] == ["rev-parse", "--show-toplevel"],
        timeout=False,
        stderr=b"fatal: detected dubious ownership in repository at '/x'",
    )
    reason = _stop(monkeypatch, capsys)
    assert "dubious ownership" in reason, "a git error was read as 'not a repository'"


def test_the_hooks_own_git_call_has_a_timeout_and_blocks_on_it(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _fake_git(monkeypatch, lambda a: a[:1] == ["status"])
    reason = _stop(monkeypatch, capsys)
    assert seen and isinstance(seen[0].get("timeout"), (int, float)), "no timeout on git status"
    assert "timed out" in reason


def test_a_git_error_in_the_hooks_own_call_blocks(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed `git status` printed nothing, which read as a clean tree."""
    _fake_git(monkeypatch, lambda a: a[:1] == ["status"], timeout=False)
    assert "something went wrong" in _stop(monkeypatch, capsys)


def test_a_fingerprint_that_times_out_blocks(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_bundle(dirty)
    _fake_git(monkeypatch, lambda a: a[:1] == ["diff"])
    reason = _stop(monkeypatch, capsys)
    assert "fingerprint" in reason and "timed out" in reason


def test_a_bundle_whose_fingerprint_is_unknown_blocks_and_says_so(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """verify.sh records `unknown` when it could not fingerprint the tree."""
    _write_bundle(dirty, fingerprint="unknown")
    assert "could not fingerprint" in _stop(monkeypatch, capsys)


def test_an_unexpected_exception_blocks_and_says_why(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(*_args: object) -> bool:
        raise ZeroDivisionError("injected")

    monkeypatch.setattr(hook, "_session_changed_code", boom)
    reason = _stop(monkeypatch, capsys)
    assert "ZeroDivisionError" in reason and "injected" in reason


def test_outside_a_repository_the_stop_is_still_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert _stop(monkeypatch, capsys) == ""
