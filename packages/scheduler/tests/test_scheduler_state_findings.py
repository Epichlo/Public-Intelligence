"""Scheduler state that drifted from what was persisted or asked for.

- M-117d383f42: InviteRegistry.reserve spent a use in memory before save_invite and
  kept it when the save raised, so the operator summary showed a use nobody made.
- M-da59262ef5 / M-9ea77fb382: GET /nodes/{id}/usage created a ledger account for
  any id it was asked about, so a read grew memory without bound.
- M-dbf95231b5: no processor rendered exc_info, so `logger.exception` logged
  `"exc_info": true` and no traceback.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator

import pytest
import structlog

from scheduler.api.usage import node_usage
from scheduler.core.credit_ledger import CreditLedger
from scheduler.core.invites import InviteCode, InviteRegistry
from scheduler.core.logging import setup_logging
from scheduler.core.metering import UsageMeter


class _InviteStore:
    """Holds copies, as a database does; `fail_saves` makes the next writes raise."""

    def __init__(self) -> None:
        self.rows: dict[str, InviteCode] = {}
        self.fail_saves = False

    async def load_invites(self) -> list[InviteCode]:
        return [row.model_copy() for row in self.rows.values()]

    async def save_invite(self, invite: InviteCode) -> None:
        if self.fail_saves:
            raise OSError("disk full")
        self.rows[invite.code_hash] = invite.model_copy()


async def test_a_failed_reserve_save_does_not_spend_the_use_in_memory() -> None:
    store = _InviteStore()
    registry = InviteRegistry(store=store)  # type: ignore[arg-type]
    code, _ = await registry.issue(label="one", max_uses=1)

    store.fail_saves = True
    with pytest.raises(OSError):
        await registry.reserve(code, "node-1")

    assert registry.summary()[0]["uses"] == 0
    assert registry.verify(code) is not None, "the unrecorded use made the code unusable"


async def test_reading_a_nodes_usage_creates_no_account() -> None:
    ledger = CreditLedger()
    await node_usage("node-typo", UsageMeter(), ledger)
    assert "node-typo" not in ledger.balances()


@pytest.fixture
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    config = structlog.get_config()
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    structlog.configure(**config)


def test_an_exception_is_logged_with_its_traceback(
    restore_logging: None, capsys: pytest.CaptureFixture[str]
) -> None:
    setup_logging("INFO")
    try:
        1 / 0  # noqa: B018
    except ZeroDivisionError:
        structlog.get_logger("t").exception("boom")
        logging.getLogger("t.std").exception("stdboom")

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    by_event = {line["event"]: line for line in lines}
    for event in ("boom", "stdboom"):
        assert "ZeroDivisionError" in str(by_event[event].get("exception", "")), by_event[event]


async def test_a_failed_issue_save_leaves_no_invite_behind() -> None:
    """M-97df9465f2: issue() put the invite in memory before save_invite.

    When the save raised, the caller never received the code, yet the record stayed
    in memory -- counted by `enforcing` and listed by `summary` until a reload.
    """
    store = _InviteStore()
    store.fail_saves = True
    registry = InviteRegistry(store=store)  # type: ignore[arg-type]

    with pytest.raises(OSError):
        await registry.issue(label="lost", max_uses=1)

    assert registry.summary() == []
