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


@pytest.mark.anyio
async def test_a_refund_after_a_refresh_does_not_lose_a_use(tmp_path: Path) -> None:
    """refresh() replaces the in-memory objects, so refund() of the object reserve()
    returned saved a detached, stale copy: A reserves, B reserves, A refunds, and the
    store said uses=0 instead of 1 -- one extra admission. Found by independent
    verification of the fix for M-3e509db54e."""
    running, _ = await _pair(tmp_path)
    code, _ = await running.issue(label="x", max_uses=2)
    a = await running.reserve(code, "a")
    await running.refresh()
    assert await running.reserve(code, "b") is not None
    assert a is not None
    await running.refund(a, "a")

    fresh = InviteRegistry(store=SQLiteStore(str(tmp_path / "state.db")))
    await fresh.load()
    invite = fresh.verify(code)
    assert invite is not None and invite.uses == 1


@pytest.mark.anyio
async def test_a_refund_does_not_undo_a_revocation(tmp_path: Path) -> None:
    running, script = await _pair(tmp_path)
    code, _ = await running.issue(label="x", max_uses=5)
    reserved = await running.reserve(code, "a")
    await script.load()
    assert await script.revoke(code)
    assert reserved is not None
    await running.refund(reserved, "a")  # admission failed after the revocation

    fresh = InviteRegistry(store=SQLiteStore(str(tmp_path / "state.db")))
    await fresh.load()
    assert fresh.verify(code) is None, "the refund wrote the unrevoked record back"


@pytest.mark.anyio
async def test_revoke_waits_for_the_invite_lock(tmp_path: Path) -> None:
    """M-033545816d: revoke must persist under the same lock as reserve/refund.

    While another writer holds the lock, revoke must not have reached its save;
    if it did not take the lock its write could interleave with that writer's.
    """
    import asyncio

    running, _ = await _pair(tmp_path)
    code, _ = await running.issue(label="x", max_uses=5)

    await running._lock.acquire()
    task = asyncio.create_task(running.revoke(code))
    await asyncio.sleep(0.05)
    assert not task.done(), "revoke ran without the invite lock"
    running._lock.release()
    assert await task is True
