"""scripts/install-hooks.sh puts the hook where git reads it, keeps yours, and gates
every push that can change a branch. Run for real against scratch repositories.

- M-4f77c62a71: the hooks path was always prefixed with the repo dir, so an absolute
  answer from git (a linked worktree) became "$repo//abs/path" and the hook was
  written where git never looks.
- M-77d522c1e2: a hooks directory whose parent did not exist failed inside a command
  substitution.
- M-6768444fd6: an existing pre-push hook was overwritten without a backup.
- M-4b71d00289: `git push origin v1.0:refs/heads/main` (a tag's commit onto a branch)
  counted as tags-only and skipped the gate.
- M-f7af1043c4: "every push now runs the full gate" was not true for tag pushes, and
  nothing checked that the hook landed where git reads.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash installer")

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "scripts" / "install-hooks.sh", repo / "scripts")
    verify = repo / "scripts" / "verify.sh"
    verify.write_text("#!/usr/bin/env bash\necho GATE-RAN\n", encoding="utf-8")
    verify.chmod(0o755)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _install(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [bash(), str(repo / "scripts" / "install-hooks.sh")],
        env=GIT_ENV,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _where_git_reads(repo: Path) -> Path:
    path = Path(_git(repo, "rev-parse", "--git-path", "hooks"))
    return (path if path.is_absolute() else repo / path).resolve() / "pre-push"


def test_a_linked_worktree_gets_the_hook_git_runs(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    worktree = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", str(worktree), "-b", "other")
    result = _install(worktree)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _where_git_reads(worktree).is_file(), result.stdout


def test_a_hooks_path_whose_parent_does_not_exist_is_created(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo, "config", "core.hooksPath", "custom/nested/hooks")
    result = _install(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (repo / "custom/nested/hooks/pre-push").is_file()


def test_an_existing_hook_is_kept(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    hook = _where_git_reads(repo)
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    result = _install(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    backups = list(hook.parent.glob("pre-push.before-install-hooks.*"))
    assert len(backups) == 1 and "echo mine" in backups[0].read_text()
    # Re-running replaces our own hook without another backup.
    assert _install(repo).returncode == 0
    assert len(list(hook.parent.glob("pre-push.before-install-hooks.*"))) == 1


def _push(repo: Path, line: str) -> str:
    result = subprocess.run(
        [str(_where_git_reads(repo)), "origin", "url"],
        input=line + "\n",
        env=GIT_ENV,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return result.stdout


def test_a_tag_pushed_onto_a_branch_runs_the_gate(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _install(repo).returncode == 0
    sha = "1" * 40
    assert "GATE-RAN" in _push(repo, f"refs/tags/v1 {sha} refs/heads/main {'0' * 40}")
    assert "GATE-RAN" not in _push(repo, f"refs/tags/v1 {sha} refs/tags/v1 {'0' * 40}")
    assert "GATE-RAN" in _push(repo, f"refs/heads/main {sha} refs/heads/main {'0' * 40}")


def test_the_closing_message_does_not_overclaim(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    out = _install(repo).stdout
    assert "Every push now runs" not in out
    assert "tags only" in out
