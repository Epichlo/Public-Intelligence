"""Numbers the Scheduler accepts or computes stay finite and in range.

Audit findings M-703924d82b, M-27fd365285, M-48db4ad207, M-45e6fb7a62,
M-0129b1402e, M-8923a73103. Each is a value that passed a check written as
`v < 0` (False for NaN), or was never checked, and then fed arithmetic or a
limit.
"""

import math

import pytest
from pydantic import ValidationError

from scheduler.core.config import Settings
from scheduler.core.credit_ledger import CreditLedger
from scheduler.core.rate_limiter import TokenBucketLimiter
from scheduler.models.node import GPUInfo
from scheduler.registry.node_registry import NodeRegistry
from scheduler.scheduler.algorithm import Scheduler
from tests.factories import make_heartbeat, make_node


def test_a_gpu_cannot_have_more_free_vram_than_it_has() -> None:
    with pytest.raises(ValidationError):
        GPUInfo(name="A", vram_total_gb=8.0, vram_available_gb=16.0)
    assert GPUInfo(name="A", vram_total_gb=8.0, vram_available_gb=8.0).vram_available_gb == 8.0


async def test_reporting_more_free_vram_than_the_card_has_buys_no_score() -> None:
    # A heartbeat is bounded by MAX_VRAM_GB, not by the registered card, so the
    # ratio can exceed 1. Unclamped, (1 - ratio) went negative and the over-reporter
    # beat an honest, equally idle node.
    registry = NodeRegistry()
    await registry.register(make_node("honest", vram=24.0))
    await registry.register(make_node("liar", vram=24.0))
    await registry.update_heartbeat(make_heartbeat("honest", vram=24.0, cpu=0.0, gpu=0.0))
    await registry.update_heartbeat(make_heartbeat("liar", vram=48.0, cpu=0.0, gpu=0.0))

    selected = await Scheduler(registry).select_node("llama3")

    assert selected.node_id == "honest"  # a tie, broken by insertion order


@pytest.mark.parametrize("duration", [float("nan"), float("inf")])
async def test_a_non_finite_duration_accrues_nothing(duration: float) -> None:
    ledger = CreditLedger()
    account = await ledger.record_host_contribution("n", vram_gb=24.0, duration_seconds=duration)
    assert math.isfinite(account.earned_credits)
    assert account.earned_credits == 0.0


@pytest.mark.parametrize(
    ("capacity", "refill"),
    [(0, 0.5), (-1, 0.5), (5, -1.0), (5, float("nan")), (5, float("inf"))],
)
def test_the_limiter_refuses_a_degenerate_configuration(capacity: int, refill: float) -> None:
    with pytest.raises(ValueError, match="must be"):
        TokenBucketLimiter(capacity=capacity, refill_rate=refill)


@pytest.mark.parametrize(
    ("env", "value"),
    [
        ("SCHEDULER_RATE_LIMIT_CAPACITY", "0"),
        ("SCHEDULER_RATE_LIMIT_REFILL", "0"),
        ("SCHEDULER_RATE_LIMIT_REFILL", "nan"),
    ],
)
def test_settings_refuse_a_degenerate_rate_limit(
    monkeypatch: pytest.MonkeyPatch, env: str, value: str
) -> None:
    monkeypatch.setenv(env, value)
    with pytest.raises(ValidationError):
        Settings()


def test_the_prefixed_field_name_sets_the_refill_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    # M-0129b1402e said a validation_alias hides SCHEDULER_<field name>. It does
    # not: with populate_by_name=True pydantic-settings also reads the prefixed
    # field name. This passed before any change; it is the not_reproduced evidence.
    monkeypatch.setenv("SCHEDULER_RATE_LIMIT_REFILL_PER_SECOND", "2.5")
    assert Settings().rate_limit_refill_per_second == 2.5


@pytest.mark.parametrize("value", ["7447", '{"a": 1}'])
def test_a_list_setting_that_is_not_a_list_is_refused(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # json-decoded to an int or dict, which the validator turned into [] without
    # a word -- an empty bootstrap list or CORS allowlist from a typo. (`null` is
    # dropped by the settings source and the default applies.)
    monkeypatch.setenv("SCHEDULER_BOOTSTRAP_ROUTERS", value)
    with pytest.raises(ValidationError):
        Settings()
