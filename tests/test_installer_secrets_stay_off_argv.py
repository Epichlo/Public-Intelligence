"""Admission secrets do not ride on a command line the installers keep alive.

Audit findings:
- M-fc7ff2b4c2: bootstrap.sh's documented one-liner put `--fleet-token TOKEN` and
  `--invite-code CODE` on the command line, where `ps` shows them to every user and
  shell history keeps them.
- M-f1c4ebc262: bootstrap.sh forwarded those flags to install.sh as argv, so they
  stayed in the process list for the whole install.
- M-79cdf85a40: install.sh accepts the secret as an argument. It still does (written
  command lines keep working), but now says why that is unwise and names the
  environment form, which install.sh has always read.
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
BOOTSTRAP = REPO_ROOT / "scripts" / "bootstrap.sh"

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="POSIX installer",
)

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **_GIT_ENV}
    )


@needs_bash
def test_bootstrap_hands_secrets_to_the_installer_through_its_environment(
    tmp_path: Path,
) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "install.sh").write_text(
        'echo "ARGV $*"\necho "ENV ${NETWORK_AUTH_TOKEN:-} ${INVITE_CODE:-}"\n'
    )
    _git(origin, "add", "install.sh")
    _git(origin, "commit", "-q", "-m", "one")

    result = subprocess.run(
        [
            bash(),
            str(BOOTSTRAP),
            "--scheduler-url",
            "https://s.example",
            "--fleet-token",
            "fleet-secret",
            "--invite-code=invite-secret",
            "--network-auth-token",
            "older-spelling",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        env={
            **os.environ,
            **_GIT_ENV,
            "PI_REPO": str(origin),
            "PI_DIR": str(tmp_path / "checkout"),
        },
        check=False,
    )
    assert result.returncode == 0, result.stderr
    argv = next(ln for ln in result.stdout.splitlines() if ln.startswith("ARGV "))
    env = next(ln for ln in result.stdout.splitlines() if ln.startswith("ENV "))
    assert argv == "ARGV --start --scheduler-url https://s.example"
    # The later spelling wins, as it would have in install.sh's own parser.
    assert env == "ENV older-spelling invite-secret"


def test_the_documented_one_liner_keeps_secrets_off_the_command_line() -> None:
    header = BOOTSTRAP.read_text(encoding="utf-8").split("set -euo pipefail", 1)[0]
    for flag in ("--fleet-token", "--network-auth-token", "--invite-code"):
        assert f"{flag} " not in header, f"bootstrap.sh's usage still passes {flag} as argv"
    assert "read -rs" in header


def _installer_copy(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "packages" / "node").mkdir(parents=True)
    (root / "packages" / "website").mkdir(parents=True)
    (root / "scripts").mkdir()
    shutil.copy2(REPO_ROOT / "install.sh", root / "install.sh")
    shutil.copy2(REPO_ROOT / "scripts" / "launch_host_node.sh", root / "scripts")
    return root


def _install(root: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [bash(), str(root / "install.sh"), "--skip-venv", "--skip-docker", *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env={**os.environ, **env},
    )


@needs_bash
def test_a_secret_on_install_sh_argv_is_warned_about(tmp_path: Path) -> None:
    root = _installer_copy(tmp_path)
    result = _install(root, "--fleet-token", "fleet-secret")
    assert result.returncode == 0, result.stdout + result.stderr
    out = result.stdout + result.stderr
    assert "process list" in out
    assert "NETWORK_AUTH_TOKEN" in out


@needs_bash
def test_a_secret_from_the_environment_is_used_without_a_warning(tmp_path: Path) -> None:
    root = _installer_copy(tmp_path)
    result = _install(root, NETWORK_AUTH_TOKEN="fleet-secret", INVITE_CODE="invite-secret")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "process list" not in result.stdout + result.stderr
    env = (root / "packages" / "node" / ".env").read_text(encoding="utf-8")
    assert "NODE_FLEET_TOKEN=fleet-secret" in env.splitlines()
    assert "NODE_INVITE_CODE=invite-secret" in env.splitlines()
