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


# --- every other place a remote URL reaches STATUS.md --------------------------------


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://alice:ghp_SECRETTOKEN@github.com/onlyowner", id="unparseable"),
        pytest.param("https://alice:ghp_SECRETTOKEN@github.com/org/.git", id="no-repo-name"),
    ],
)
def test_a_slug_failure_reason_carries_no_credential(url: str) -> None:
    """M-46c849ebe1, M-b1bdb2f546: the reason quoted the raw URL into STATUS.md."""
    slug, reason = gs._parse_github_slug(url)
    assert slug == ""
    assert reason, "a failure must still say why"
    assert "SECRETTOKEN" not in reason


def test_the_repo_facts_table_carries_no_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-63203056af: the Repo facts table printed `git remote get-url origin` verbatim."""

    def fake_run(cmd: list[str], *a: Any, **k: Any) -> tuple[int, str]:
        if cmd[:3] == ["git", "remote", "get-url"]:
            return 0, "https://alice:ghp_SECRETTOKEN@github.com/org/repo.git\n"
        return 1, ""

    monkeypatch.setattr(gs, "run", fake_run)
    section = "\n".join(gs.repo_facts_section())
    assert "SECRETTOKEN" not in section
    assert "github.com/org/repo.git" in section


def test_a_password_containing_an_at_sign_is_redacted_whole() -> None:
    """`[^/@]+@` stopped at the first '@', leaving the rest of the password behind."""
    redacted = gs.redact_url_credentials("https://alice:pa@ssSECRET@github.com/org/repo")
    assert "SECRET" not in redacted
    assert redacted == "https://github.com/org/repo"
