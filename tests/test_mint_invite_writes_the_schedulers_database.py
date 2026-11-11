"""scripts/mint_invite.py writes the Scheduler's database or refuses.

M-ba4bb20303: the database path was resolved against the script's own working
directory and environment, and SQLiteStore creates a missing file. So a code issued
with the wrong cwd or .env landed in a fresh database no Scheduler reads, and the
script printed it as if it would work.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _mint(cwd: Path, db: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "mint_invite.py"), *args],
        cwd=cwd,
        env={**os.environ, "SCHEDULER_DATABASE_PATH": str(db)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_a_database_no_scheduler_created_is_refused(tmp_path: Path) -> None:
    db = tmp_path / "not-the-schedulers.db"
    result = _mint(tmp_path, db, "--issue", "--label", "x")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Invite code" not in result.stdout
    assert not db.exists(), "the script created a database nothing reads"
    assert str(db) in result.stderr


def test_an_existing_database_is_used_and_named(tmp_path: Path) -> None:
    db = tmp_path / "scheduler.db"
    sqlite3.connect(db).close()  # as the Scheduler leaves it on first start
    result = _mint(tmp_path, db, "--issue", "--label", "x")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Invite code" in result.stdout
    assert f"Using Scheduler database {db.resolve()}" in result.stderr
