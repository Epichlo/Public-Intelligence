"""scripts/mint_invite.py writes the Scheduler's database or refuses.

M-ba4bb20303: the database path was resolved against the script's own working
directory and environment, and SQLiteStore creates a missing file. So a code issued
with the wrong cwd or .env landed in a fresh database no Scheduler reads, and the
script printed it as if it would work.

Existing is not enough either: any SQLite file at that path (another program's, or
one `sqlite3` made by hand) used to be accepted, and SQLiteStore then wrote its tables
into it. The Scheduler records `schema_meta.schema_version` on its first start, so a
file without that row is not one a Scheduler made.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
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


def _scheduler_database(db: Path) -> None:
    """What the Scheduler leaves on its first start: the store's schema, version row."""
    sys.path.insert(0, str(REPO_ROOT / "packages" / "scheduler" / "src"))
    from scheduler.persistence import SQLiteStore

    store = SQLiteStore(db)
    store._conn.close()  # first use creates the schema and records schema_version


def _tables(db: Path) -> list[str]:
    with sqlite3.connect(db) as conn:
        return [row[0] for row in conn.execute("SELECT name FROM sqlite_master")]


def test_a_sqlite_file_no_scheduler_made_is_refused_and_left_alone(tmp_path: Path) -> None:
    db = tmp_path / "someone-elses.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE other (x)")
    result = _mint(tmp_path, db, "--issue", "--label", "x")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Invite code" not in result.stdout
    assert "not a Scheduler database" in result.stderr
    assert _tables(db) == ["other"], "the refused file was written to"


def test_a_file_that_is_not_sqlite_is_refused(tmp_path: Path) -> None:
    db = tmp_path / "notes.db"
    db.write_text("not a database\n", encoding="utf-8")
    result = _mint(tmp_path, db, "--list")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "not a Scheduler database" in result.stderr
    assert db.read_text(encoding="utf-8") == "not a database\n"


def test_an_existing_database_is_used_and_named(tmp_path: Path) -> None:
    db = tmp_path / "scheduler.db"
    _scheduler_database(db)
    result = _mint(tmp_path, db, "--issue", "--label", "x")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Invite code" in result.stdout
    assert f"Using Scheduler database {db.resolve()}" in result.stderr


def _wal_database_left_by_a_crash(db: Path, statements: list[str]) -> None:
    """A WAL-mode file whose last commits are still only in `-wal`, as after a crash.

    The files are copied while the writer is still open, so nothing has been
    checkpointed. A read-write connection that is the last to close checkpoints the
    log into the main file and deletes `-wal`; a read-only one cannot.
    """
    src = db.with_name("writer.db")
    conn = sqlite3.connect(src)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        for statement in statements:
            conn.execute(statement)
        conn.commit()
        for suffix in ("", "-wal", "-shm"):
            Path(f"{db}{suffix}").write_bytes(Path(f"{src}{suffix}").read_bytes())
    finally:
        conn.close()


def test_the_probe_does_not_checkpoint_a_refused_file(tmp_path: Path) -> None:
    """The probe opens read-only, so a refused WAL database keeps its log untouched."""
    db = tmp_path / "someone-elses.db"
    _wal_database_left_by_a_crash(db, ["CREATE TABLE other (x)", "INSERT INTO other VALUES (1)"])
    wal = Path(f"{db}-wal")
    before = (db.read_bytes(), wal.read_bytes())
    result = _mint(tmp_path, db, "--list")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "not a Scheduler database" in result.stderr
    assert wal.exists(), "the probe checkpointed and deleted the refused file's -wal"
    assert (db.read_bytes(), wal.read_bytes()) == before, "the refused file was written to"


def test_a_schema_meta_table_without_the_version_row_is_refused(tmp_path: Path) -> None:
    """The table alone is not enough: the Scheduler always records schema_version."""
    db = tmp_path / "half-made.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO schema_meta VALUES ('something_else', '1')")
        conn.commit()
    result = _mint(tmp_path, db, "--issue", "--label", "x")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Invite code" not in result.stdout
    assert "not a Scheduler database" in result.stderr
    assert _tables(db) == ["schema_meta", "sqlite_autoindex_schema_meta_1"]
