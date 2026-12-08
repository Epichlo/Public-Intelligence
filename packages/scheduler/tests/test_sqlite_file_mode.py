"""The Scheduler's SQLite file holds node credentials: only its owner may read it.

It was created with the process umask, which on a default system is 0644 --
readable by every local user, who could then present any node's credential
(audit finding M-43865eacc2).
"""

import os
import stat
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from scheduler.persistence.sqlite_store import SQLiteStore

# D23: POSIX permission bits. On Windows `chmod(0o600)` only toggles the read-only
# flag, so the mode reads 0o666 whatever the store does; the file is protected by the
# ACL of the profile directory it lives in, which this suite does not model.
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits; Windows uses ACLs (D23)"
)


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def permissive_umask() -> Iterator[None]:
    old = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(old)


@pytest.mark.usefixtures("permissive_umask")
async def test_a_new_database_and_its_wal_are_owner_only(tmp_path: Path) -> None:
    db = tmp_path / "scheduler.db"
    store = SQLiteStore(db)
    await store.save_node_token("node-a", "secret-token")

    assert mode(db) == 0o600
    for sidecar in (Path(f"{db}-wal"), Path(f"{db}-shm")):
        if sidecar.exists():
            assert mode(sidecar) & 0o077 == 0, sidecar


@pytest.mark.usefixtures("permissive_umask")
async def test_an_existing_world_readable_database_is_tightened(tmp_path: Path) -> None:
    db = tmp_path / "scheduler.db"
    db.touch()
    db.chmod(0o644)
    store = SQLiteStore(db)
    await store.save_node_token("node-a", "secret-token")

    assert mode(db) == 0o600
