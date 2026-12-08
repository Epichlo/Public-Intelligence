"""install.sh creates its secret-bearing env files 0600 from the first byte.

Both files were written with the caller's umask (commonly 022, so 0644) and only then
`chmod 600 ... || true`'d: briefly world-readable, and left world-readable for good
wherever chmod fails -- the `|| true` hid that. Audit finding M-033a3339fc.

Run for real against a throwaway copy, as `test_installer_defaults.py` does, with a
`chmod` on PATH that refuses mode 600: what remains is the mode the file was born with.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes; install.sh is bash")
def test_the_env_files_are_born_private(tmp_path: Path) -> None:
    work = tmp_path / "repo"
    shutil.copytree(
        REPO_ROOT,
        work,
        ignore=shutil.ignore_patterns(
            ".git", ".venv", "node_modules", "__pycache__", "*.db", ".next", ".env", ".env.local"
        ),
        symlinks=True,
    )
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    real_chmod = shutil.which("chmod")
    assert real_chmod
    fake = fake_bin / "chmod"
    fake.write_text(
        f'#!/bin/sh\n[ "$1" = "600" ] && exit 1\nexec {real_chmod} "$@"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)

    env = {**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}"}
    result = subprocess.run(
        [
            bash(),
            "-c",
            'umask 022 && exec bash "$0" "$@"',
            str(work / "install.sh"),
            "--skip-venv",
            "--skip-docker",
            "--force",
        ],
        capture_output=True,
        text=True,
        timeout=300,
        cwd=work,
        env=env,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]

    for relative in ("packages/node/.env", "packages/website/.env.local"):
        mode = stat.S_IMODE((work / relative).stat().st_mode)
        assert mode == 0o600, f"{relative} was created with mode {oct(mode)}"
