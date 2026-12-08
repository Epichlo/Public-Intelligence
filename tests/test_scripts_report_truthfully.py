"""Installer and operator scripts do what their output says.

Audit findings:
- M-ccb97355cf: install.sh exited 0 on an unknown option, through usage().
- M-dd9fd4fdea: a fleet token went into a sed replacement unescaped, so '&' and '|'
  corrupted it on the upgrade path.
- M-2a2eb5d5f5: on the upgrade path the dashboard's NODE_AUTH_TOKEN got a fresh
  random value while the node kept its existing one, so the dashboard 401'd.
- M-06030fb85b / M-e55b6566c0: mint_invite.py ran --issue and dropped --revoke when
  both were given, and treated `--revoke ""` as a listing that exits 0.
- M-c74f2e9a27: generate_status.py labelled pytest's "no tests collected" (exit 5)
  FAIL rather than NOT RUN.
- M-2d04e5a921: a '|' in the commit subject shifted the author and date fields.
- M-2ef7187d69: a CI run for HEAD still in progress, skipped, neutral or cancelled
  was reported FAIL; it tested nothing, so it is UNVERIFIED.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="install.sh is the POSIX installer",
)


def _installer_copy(tmp_path: Path) -> Path:
    """A throwaway tree holding only what install.sh touches with --skip-venv."""
    root = tmp_path / "repo"
    (root / "packages" / "node").mkdir(parents=True)
    (root / "packages" / "website").mkdir(parents=True)
    (root / "scripts").mkdir()
    shutil.copy2(REPO_ROOT / "install.sh", root / "install.sh")
    shutil.copy2(REPO_ROOT / "scripts" / "launch_host_node.sh", root / "scripts")
    return root


def _install(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [bash(), str(root / "install.sh"), "--skip-venv", "--skip-docker", *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _env_value(path: Path, key: str) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    raise AssertionError(f"{key} not in {path.name}")


@needs_bash
def test_an_unknown_option_fails(tmp_path: Path) -> None:
    result = _install(_installer_copy(tmp_path), "--no-such-flag")
    assert result.returncode != 0
    assert "Unknown option" in result.stdout + result.stderr


@needs_bash
def test_a_rotated_fleet_token_is_written_verbatim(tmp_path: Path) -> None:
    root = _installer_copy(tmp_path)
    env = root / "packages" / "node" / ".env"
    env.write_text("NODE_NETWORK_AUTH_TOKEN=existing\nNODE_FLEET_TOKEN=old\n")

    token = r"a&b|c\d"
    result = _install(root, "--fleet-token", token)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _env_value(env, "NODE_FLEET_TOKEN") == token


@needs_bash
def test_the_dashboard_gets_the_credential_the_node_kept(tmp_path: Path) -> None:
    root = _installer_copy(tmp_path)
    env = root / "packages" / "node" / ".env"
    env.write_text("NODE_NETWORK_AUTH_TOKEN=existing-node-credential\n")

    result = _install(root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _env_value(env, "NODE_NETWORK_AUTH_TOKEN") == "existing-node-credential"
    web_env = root / "packages" / "website" / ".env.local"
    assert _env_value(web_env, "NODE_AUTH_TOKEN") == "existing-node-credential"


def _mint(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "SCHEDULER_DATABASE_PATH": str(tmp_path / "invites.db")}
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "mint_invite.py"), *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_issue_and_revoke_together_are_refused(tmp_path: Path) -> None:
    result = _mint(tmp_path, "--issue", "--revoke", "some-code")
    assert result.returncode == 2
    assert "Invite code" not in result.stdout


def test_an_empty_revoke_is_refused_not_listed(tmp_path: Path) -> None:
    result = _mint(tmp_path, "--revoke", "")
    assert result.returncode == 2
    assert "No invites issued" not in result.stdout


def _generator() -> Any:
    path = REPO_ROOT / "scripts" / "generate_status.py"
    spec = importlib.util.spec_from_file_location("generate_status_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses resolve their module here
    spec.loader.exec_module(module)
    return module


def test_a_suite_that_collected_nothing_is_not_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    gen = _generator()
    monkeypatch.setattr(gen, "run", lambda *_a, **_k: (5, "no tests ran in 0.01s"))
    result = gen.run_suite("x", Path(sys.executable), tmp_path)
    assert result.status == "NOT RUN"


def test_a_pipe_in_the_subject_keeps_author_and_date(monkeypatch: pytest.MonkeyPatch) -> None:
    gen = _generator()
    real_run = gen.run

    def fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> tuple[int, str]:
        if cmd[:2] == ["git", "log"]:
            sep = "\x1f" if "%x1f" in cmd[3] else "|"
            return 0, sep.join(["abc1234", "fix: a | b", "Ada", "2026-11-08 10:00:00 +0000"])
        result: tuple[int, str] = real_run(cmd, *args, **kwargs)
        return result

    monkeypatch.setattr(gen, "run", fake_run)
    signals = gen.git_signals()
    assert signals["subject"] == "fix: a | b"
    assert signals["author"] == "Ada"
    assert signals["date"] == "2026-11-08 10:00:00 +0000"


@pytest.mark.parametrize("conclusion", [None, "", "skipped", "neutral", "cancelled"])
def test_a_run_that_did_not_finish_testing_is_unverified(conclusion: str | None) -> None:
    gen = _generator()
    status, reason = gen._runs_verdict([{"headSha": "f" * 40, "conclusion": conclusion}], "f" * 40)
    assert status == "UNVERIFIED"
    assert (conclusion or "in progress") in reason


def test_a_failed_run_is_still_a_failure() -> None:
    gen = _generator()
    status, _ = gen._runs_verdict([{"headSha": "f" * 40, "conclusion": "failure"}], "f" * 40)
    assert status == "FAIL"
