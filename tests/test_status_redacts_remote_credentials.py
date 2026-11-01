"""STATUS.md must never carry a credential from a remote URL.

`git_signals` copied the first line of `git remote -v` into STATUS.md, which is
committed and pushed. A remote cloned as https://user:token@host/... put the token
in the repository. Audit finding M-818ad71835.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "generate_status_redact", REPO_ROOT / "scripts" / "generate_status.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["generate_status_redact"] = module
    spec.loader.exec_module(module)
    return module


gs = _load()


@pytest.mark.parametrize(
    "remote",
    [
        "origin\thttps://alice:ghp_SECRETTOKEN@github.com/org/repo.git (fetch)",
        "origin\thttps://ghp_SECRETTOKEN@github.com/org/repo.git (fetch)",
        "origin\thttps://x-access-token:ghp_SECRETTOKEN@github.com/org/repo (fetch)",
    ],
)
def test_remote_credentials_never_reach_the_signals(
    monkeypatch: pytest.MonkeyPatch, remote: str
) -> None:
    def fake_run(cmd: list[str], *a: Any, **k: Any) -> tuple[int, str]:
        return (0, remote) if cmd[:2] == ["git", "remote"] else (1, "")

    monkeypatch.setattr(gs, "run", fake_run)
    signal = gs.git_signals()["remote"]
    assert "SECRETTOKEN" not in signal
    assert "github.com/org/repo" in signal


def test_a_plain_remote_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = "origin\thttps://github.com/org/repo.git (fetch)"
    monkeypatch.setattr(
        gs, "run", lambda cmd, *a, **k: (0, plain) if cmd[:2] == ["git", "remote"] else (1, "")
    )
    assert gs.git_signals()["remote"] == plain


def test_an_ssh_remote_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    ssh = "origin\tgit@github.com:org/repo.git (fetch)"
    monkeypatch.setattr(
        gs, "run", lambda cmd, *a, **k: (0, ssh) if cmd[:2] == ["git", "remote"] else (1, "")
    )
    assert gs.git_signals()["remote"] == ssh
