"""A host's credit for a request does not depend on the tokens it recorded.

Streamed mesh requests recorded before dbce566 have an overstated
`completion_tokens`. Those rows are left as they are, which is only safe because a
credit is machine-time and never a function of the token count. This holds that.
See specs/past-streamed-token-counts.md.
"""

import inspect
import itertools
from dataclasses import dataclass
from typing import cast
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI

from scheduler.core.credit_ledger import CreditLedger
from scheduler.core.metering import UsageMeter
from tests import test_graceful_degradation as degradation

NODE_ID = degradation.NODE_ID
key_pair = degradation.key_pair
auth = degradation.auth


@dataclass
class _Served:
    """What one served completion left behind, typed so a misspelt read fails mypy."""

    usage_meter: UsageMeter
    ledger: CreditLedger


def _serve(key_pair: tuple[rsa.RSAPrivateKey, str], auth: dict[str, str], text: str) -> _Served:
    """One completion returning `text`, on a clock that advances one second per reading."""
    client = degradation._app(key_pair)
    clock = itertools.count(start=1000.0, step=1.0)
    with (
        patch("scheduler.api.openai.time.perf_counter", side_effect=lambda: next(clock)),
        patch(
            "scheduler.api.openai.infer_once",
            new=AsyncMock(return_value={"response": text, "model": "llama3"}),
        ),
    ):
        response = degradation._complete(client, auth)
    assert response.status_code == 200, response.text
    state = cast(FastAPI, client.app).state
    return _Served(usage_meter=state.usage_meter, ledger=state.ledger)


def test_the_same_machine_time_earns_the_same_credit_whatever_the_token_count(
    key_pair: tuple[rsa.RSAPrivateKey, str], auth: dict[str, str]
) -> None:
    short = _serve(key_pair, auth, "Hi.")
    long = _serve(key_pair, auth, "word " * 4000)

    short_record = short.usage_meter.recent(node_id=NODE_ID, limit=1)[0]
    long_record = long.usage_meter.recent(node_id=NODE_ID, limit=1)[0]
    assert long_record.completion_tokens > 100 * max(1, short_record.completion_tokens)
    assert long_record.duration_seconds == short_record.duration_seconds

    credit = short.ledger.balances()[NODE_ID]
    assert credit > 0
    assert long.ledger.balances()[NODE_ID] == credit


def test_the_ledger_is_not_given_a_token_count() -> None:
    """Nothing to depend on: accrual takes hardware and duration, and no token figure."""
    parameters = inspect.signature(CreditLedger.record_host_contribution).parameters

    assert not [name for name in parameters if "token" in name]
    assert {"vram_gb", "duration_seconds"} <= set(parameters)
