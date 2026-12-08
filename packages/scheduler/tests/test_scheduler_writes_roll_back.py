"""Scheduler state that a failed write or a bad figure used to corrupt.

Audit findings:
- M-8205501e01 / M-e58ba557da: CreditLedger changed a balance in memory before
  save_account and kept the change when the save raised, so memory and the store
  disagreed until restart -- and the restart then silently reverted it.
- M-f9af7abd5d: InviteRegistry.revoke set `revoked` before save_invite and kept it on
  failure, so the operator's summary said "revoked" about a code the store still honours.
- M-cf310fde91: UsageMeter.recent(limit=0) returned the whole buffer (`records[-0:]`),
  and a negative limit sliced from the front.
- M-a2a235dc6e: release_assignment popped the OLDEST in-flight entry, whoever's it
  was. Once a request's entry had expired, its release removed a live request's.
- M-0d326ea16f: float() on a node's reported queue depth, CPU or reliability raised
  out of score_nodes for a None or non-numeric value, failing every match.
"""

from __future__ import annotations

from typing import Any

import pytest

from scheduler.core.credit_ledger import CreditAccount, CreditLedger
from scheduler.core.engine import SchedulingEngine
from scheduler.core.invites import InviteCode, InviteRegistry
from scheduler.core.matchmaker import CapabilityMatchmaker
from scheduler.core.metering import UsageMeter, UsageRecord
from tests.factories import make_node


class _AccountStore:
    def __init__(self) -> None:
        self.fail_saves = False

    async def save_account(self, account: CreditAccount) -> None:
        if self.fail_saves:
            raise OSError("disk full")


async def test_a_failed_save_does_not_credit_memory() -> None:
    store = _AccountStore()
    ledger = CreditLedger(store=store)  # type: ignore[arg-type]
    await ledger.record_host_contribution("n", vram_gb=8.0, duration_seconds=3600.0)
    before = ledger.get_or_create_account("n").earned_credits
    assert before > 0

    store.fail_saves = True
    with pytest.raises(OSError):
        await ledger.record_host_contribution("n", vram_gb=8.0, duration_seconds=3600.0)
    assert ledger.get_or_create_account("n").earned_credits == before


async def test_a_failed_save_does_not_deduct_memory() -> None:
    store = _AccountStore()
    ledger = CreditLedger(store=store)  # type: ignore[arg-type]
    await ledger.deduct_usage("t", 5.0)

    store.fail_saves = True
    with pytest.raises(OSError):
        await ledger.deduct_usage("t", 7.0)
    assert ledger.get_or_create_account("t").consumed_credits == 5.0


class _InviteStore:
    def __init__(self) -> None:
        self.rows: dict[str, InviteCode] = {}
        self.fail_saves = False

    async def load_invites(self) -> list[InviteCode]:
        return [row.model_copy() for row in self.rows.values()]

    async def save_invite(self, invite: InviteCode) -> None:
        if self.fail_saves:
            raise OSError("disk full")
        self.rows[invite.code_hash] = invite.model_copy()


async def test_a_failed_revoke_save_leaves_the_code_unrevoked_in_memory() -> None:
    store = _InviteStore()
    registry = InviteRegistry(store=store)  # type: ignore[arg-type]
    code, _ = await registry.issue(label="one", max_uses=1)

    store.fail_saves = True
    with pytest.raises(OSError):
        await registry.revoke(code)

    assert registry.summary()[0]["revoked"] is False
    assert registry.verify(code) is not None


@pytest.mark.parametrize("limit", [0, -1, -5])
async def test_a_non_positive_limit_returns_nothing(limit: int) -> None:
    meter = UsageMeter()
    for i in range(3):
        await meter.record(UsageRecord(request_id=f"r{i}", tenant_id="t", node_id="n", model="m"))
    assert meter.recent(limit=limit) == []
    assert [r.request_id for r in meter.recent(limit=2)] == ["r2", "r1"]


def test_releasing_an_expired_assignment_leaves_a_live_one() -> None:
    now = [0.0]
    engine = SchedulingEngine(
        None,  # type: ignore[arg-type]
        CapabilityMatchmaker(None),  # type: ignore[arg-type]
        in_flight_ttl_seconds=10.0,
        clock=lambda: now[0],
    )
    engine.mark_assigned("n", "old")
    now[0] = 20.0
    assert engine.in_flight_pressure("n") == 0  # "old" expired and was pruned
    engine.mark_assigned("n", "live")
    engine.release_assignment("n", "old")
    assert engine.in_flight_pressure("n") == 1, "the expired request's release took the live one"
    engine.release_assignment("n", "live")
    assert engine.in_flight_pressure("n") == 0


@pytest.mark.parametrize("bad", [None, "busy", [], {}])
def test_a_non_numeric_figure_scores_as_the_worst_case(bad: Any) -> None:
    class _Registry:
        def __init__(self) -> None:
            self._telemetry = {
                "bad": {"current_queue_depth": bad, "cpu_utilization": bad, "reliability": bad},
                "good": {"current_queue_depth": 0, "cpu_utilization": 0.0, "reliability": 1.0},
            }
            self._heartbeats: dict[str, Any] = {}

    matchmaker = CapabilityMatchmaker(_Registry())  # type: ignore[arg-type]
    ranked = matchmaker.score_nodes({}, [make_node("bad"), make_node("good")])
    assert [node.node_id for node, _ in ranked] == ["good", "bad"]
