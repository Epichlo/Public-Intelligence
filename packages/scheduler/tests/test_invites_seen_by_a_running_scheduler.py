"""Invites minted or revoked by scripts/mint_invite.py must reach a RUNNING Scheduler.

The script opens its own InviteRegistry over the same database. The Scheduler's
registry was loaded once at startup and consulted only its memory, so -- audit
finding M-3e509db54e, and worse than it stated:

- a code revoked by the script kept admitting nodes until a restart;
- the next admission then wrote the stale, unrevoked record back over the
  revocation, undoing it permanently;
- the first code minted while running did not turn enforcement on.
"""

from pathlib import Path

import pytest

from scheduler.core.invites import InviteRegistry
from scheduler.persistence import SQLiteStore


async def _pair(tmp_path: Path) -> tuple[InviteRegistry, InviteRegistry]:
    db = str(tmp_path / "state.db")
    running = InviteRegistry(store=SQLiteStore(db))
    await running.load()
    script = InviteRegistry(store=SQLiteStore(db))
    await script.load()
    return running, script


@pytest.mark.anyio
async def test_a_code_revoked_by_the_script_stops_admitting(tmp_path: Path) -> None:
    running, script = await _pair(tmp_path)
    code, _ = await running.issue(label="x", max_uses=5)
    await script.load()
    assert await script.revoke(code)

    await running.refresh()
    assert await running.reserve(code, "n1") is None


@pytest.mark.anyio
async def test_admission_does_not_undo_a_revocation(tmp_path: Path) -> None:
    running, script = await _pair(tmp_path)
    code, _ = await running.issue(label="x", max_uses=5)
    await script.load()
    assert await script.revoke(code)

    await running.refresh()
    # Admitting with the code saves its record back. From a stale in-memory copy
    # that record still says "not revoked", which overwrote the revocation.
    await running.reserve(code, "n1")

    fresh = InviteRegistry(store=SQLiteStore(str(tmp_path / "state.db")))
    await fresh.load()
    assert fresh.verify(code) is None, "the revocation was overwritten"


@pytest.mark.anyio
async def test_the_first_code_minted_while_running_turns_enforcement_on(tmp_path: Path) -> None:
    running, script = await _pair(tmp_path)
    assert running.enforcing is False
    code, _ = await script.issue(label="first", max_uses=1)

    await running.refresh()
    assert running.enforcing is True
    assert await running.reserve(code, "n1") is not None
