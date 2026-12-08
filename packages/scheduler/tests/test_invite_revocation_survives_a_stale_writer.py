"""A revocation made by scripts/mint_invite.py must not be undone by the Scheduler.

Two processes write one invites table: the Scheduler (reserve/refund) and the
script (issue/revoke). Each holds only its own lock. `reserve` reloads, changes
`uses`, and upserts the WHOLE row, so a revoke committed between its reload and its
save was overwritten with `revoked = 0` and the code admitted nodes again
(M-30734c0000). Revocation is one-way, so the store now keeps it once written.
"""

from pathlib import Path

import pytest

from scheduler.core.invites import InviteCode, InviteRegistry
from scheduler.persistence.sqlite_store import SQLiteStore


@pytest.mark.asyncio
async def test_a_revoke_between_reload_and_save_stays_revoked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "scheduler.db"
    scheduler_store = SQLiteStore(db)
    script_store = SQLiteStore(db)
    scheduler = InviteRegistry(store=scheduler_store)
    script = InviteRegistry(store=script_store)
    await scheduler.load()
    await script.load()

    code, _ = await script.issue(label="lab", max_uses=4)

    # The interleaving: the script's revoke commits right after the Scheduler's
    # reserve has read the row and before it writes its copy back.
    real_load = scheduler_store.load_invites
    revoked = False

    async def load_then_script_revokes() -> list[InviteCode]:
        nonlocal revoked
        rows = await real_load()
        if not revoked:
            revoked = True
            assert await script.revoke(code)
        return rows

    monkeypatch.setattr(scheduler_store, "load_invites", load_then_script_revokes)
    await scheduler.reserve(code, "node-a")
    monkeypatch.undo()

    fresh = InviteRegistry(store=SQLiteStore(db))
    await fresh.load()
    assert fresh.verify(code) is None, "the script's revocation was overwritten"
    assert await fresh.reserve(code, "node-b") is None
