"""scripts/bootstrap.sh, executed against a throwaway local origin.

The origin's install.sh only prints its arguments, so these tests exercise the fetch
logic -- clone, update, branch -- and nothing the real installer does.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BOOTSTRAP = REPO_ROOT / "scripts" / "bootstrap.sh"

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **_GIT_ENV}
    )


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    repo = tmp_path / "origin"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "install.sh").write_text('echo "INSTALL $*"\n')
    _git(repo, "add", "install.sh")
    _git(repo, "commit", "-q", "-m", "one")
    # `other` descends from main, so a `pull --ff-only origin other` into main succeeds.
    _git(repo, "checkout", "-q", "-b", "other")
    (repo / "marker").write_text("other\n")
    _git(repo, "add", "marker")
    _git(repo, "commit", "-q", "-m", "two")
    _git(repo, "checkout", "-q", "main")
    return repo


def _bootstrap(cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(BOOTSTRAP), "--fleet-token", "X"],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, **_GIT_ENV, **env},
    )


def test_a_relative_local_repo_path_clones(origin: Path, tmp_path: Path) -> None:
    """M-87e7ce702e: `file://` + a relative path made git read `..` as the URL's host."""
    result = _bootstrap(tmp_path, PI_REPO="origin", PI_DIR=str(tmp_path / "checkout"))
    assert result.returncode == 0, result.stderr
    assert "INSTALL --start --fleet-token X" in result.stdout


def test_a_changed_branch_is_not_merged_into_the_old_one(origin: Path, tmp_path: Path) -> None:
    """M-a9fc4c0613 / M-5aa91ea4da: re-running with another PI_BRANCH.

    The update path ran `git pull origin $PI_BRANCH` on whatever branch was checked
    out, so `other` was merged into `main` and the installer ran on a tree that is
    neither branch. It must refuse instead.
    """
    checkout = tmp_path / "checkout"
    first = _bootstrap(tmp_path, PI_REPO=str(origin), PI_DIR=str(checkout), PI_BRANCH="main")
    assert first.returncode == 0, first.stderr

    second = _bootstrap(tmp_path, PI_REPO=str(origin), PI_DIR=str(checkout), PI_BRANCH="other")
    assert second.returncode != 0, second.stdout
    assert "INSTALL" not in second.stdout
    assert not (checkout / "marker").exists(), "PI_BRANCH=other was merged into main"


def test_rerunning_on_the_same_branch_updates_and_installs(origin: Path, tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    assert _bootstrap(tmp_path, PI_REPO=str(origin), PI_DIR=str(checkout)).returncode == 0
    again = _bootstrap(tmp_path, PI_REPO=str(origin), PI_DIR=str(checkout))
    assert again.returncode == 0, again.stderr
    assert "INSTALL --start" in again.stdout
