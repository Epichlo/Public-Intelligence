"""A served request is recorded, and the node that served it is credited (3.2, 3.3).

`CreditLedger` has existed and been unit-tested since long before this, with **no
caller anywhere in the running application** -- its own docstring said so, and
ROADMAP 3.3 was marked *partial* on exactly that basis. Hosts earned nothing because
nothing ever called `record_host_contribution`. These tests are what make 3.3 real:
they drive the gateway and then assert on the ledger and the meter, so a future
refactor that quietly unhooks the accrual fails here rather than being noticed months
later by a host asking why their balance is zero.

**Credits are an accounting unit, not a currency** -- see
`docs/decisions/D2-economics.md`. Nothing here is redeemable.
"""

from __future__ import annotations

import time as _real_time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER
from scheduler.core.config import Settings, get_settings
from scheduler.core.rate_limiter import TokenBucketLimiter
from scheduler.main import create_app
from scheduler.models.node import GPUInfo, Node
from tests.responses import HTTPResponse

NODE_ID = "node-meter-1"
FLEET_TOKEN = "test-token"
# Dashboard reads (/usage, /nodes/{id}/usage) are operator-only since decision D11.
OPERATOR_TOKEN = "test-operator-token"
OPERATOR_READ = {"X-Network-Auth-Token": FLEET_TOKEN, "X-Operator-Token": OPERATOR_TOKEN}


class _FrozenWallClock:
    """A stand-in for the `time` module whose WALL clock never advances.

    This reproduces, deterministically and on any platform, the condition that
    made all three Windows CI legs red from 2026-08-09 to 2026-08-17: on Windows
    `time.time()` has a resolution of roughly 15ms, so a request served by a
    mock completes inside a single tick and measures **exactly 0.0 seconds**.
    Credit accrues as `vram_gb * (duration / 3600) * rate`, so a zero duration
    zeroes the product and the host is credited nothing.

    Everything except `time()` delegates to the real module, so `perf_counter()`
    -- the monotonic clock elapsed time is supposed to be measured with -- keeps
    working. That is what makes this a fair test rather than a rigged one: it
    freezes only the clock that was the wrong tool, and the fix is to stop
    reaching for it.
    """

    def time(self) -> float:
        return 1_000_000.0

    def __getattr__(self, name: str) -> Any:
        return getattr(_real_time, name)


@pytest.fixture(scope="module")
def key_pair() -> tuple[rsa.RSAPrivateKey, str]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = (
        private.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    return private, public_pem


@pytest.fixture
def client(key_pair: tuple[rsa.RSAPrivateKey, str]) -> TestClient:
    _, public_pem = key_pair
    app = create_app(
        jwt_public_key=public_pem,
        # The default bucket is capacity 5, refill 0.5/s, which several requests in
        # one test would trip.
        rate_limiter=TokenBucketLimiter(capacity=100, refill_rate=100.0),
    )
    # The read surface is guarded by the fleet credential. `verify_auth_token` fails
    # CLOSED when none is configured (every request 401s), so without this override
    # the 401 tests would pass for the wrong reason and the 200 tests could not pass
    # at all. (Corrected 2026-11-25, M-56104d9a98: this said "a no-op when none is
    # configured", which stopped being true when the fail-open default was removed.)
    app.dependency_overrides[get_settings] = lambda: Settings(
        network_auth_token=FLEET_TOKEN, operator_token=OPERATOR_TOKEN
    )
    app.state.registry._nodes[NODE_ID] = Node(
        node_id=NODE_ID,
        hostname="host-1",
        ip_address="10.0.0.5",
        region="us-east",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=16,
        ram_total_gb=64.0,
        available_models=["llama3"],
    )
    return TestClient(app)


@pytest.fixture
def auth(key_pair: tuple[rsa.RSAPrivateKey, str]) -> dict[str, str]:
    private, _ = key_pair
    token = jwt.encode(
        {
            "sub": "u",
            "tenant_id": "tenant-a",
            "iat": datetime.now(UTC),
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "exp": datetime.now(UTC) + timedelta(minutes=10),
        },
        private,
        algorithm="RS256",
    )
    return {"Authorization": f"Bearer {token}"}


def _complete(client: TestClient, auth: dict[str, str], stream: bool = False) -> HTTPResponse:
    return client.post(
        "/v1/chat/completions",
        headers=auth,
        json={
            "model": "llama3",
            "messages": [{"role": "user", "content": "What is the capital of France?"}],
            "stream": stream,
        },
    )


def test_a_completed_request_is_metered(client: TestClient, auth: dict[str, str]) -> None:
    """The record exists, names the serving node, and carries token counts."""
    with patch(
        "scheduler.api.openai.infer_once",
        new=AsyncMock(return_value={"response": "Paris is the capital of France."}),
    ):
        assert _complete(client, auth).status_code == 200

    records = cast(FastAPI, client.app).state.usage_meter.recent()
    assert len(records) == 1

    record = records[0]
    assert record.node_id == NODE_ID
    assert record.tenant_id == "tenant-a"
    assert record.model == "llama3"
    assert record.prompt_tokens > 0
    assert record.completion_tokens > 0
    assert record.succeeded is True


def test_the_serving_node_is_credited(client: TestClient, auth: dict[str, str]) -> None:
    """ROADMAP 3.3. The ledger had no caller in the app until now.

    Asserted as "greater than zero" rather than an exact figure: the accrual is
    VRAM-hours over a real elapsed duration, so pinning a value would pin the speed
    of the test machine.
    """
    ledger = cast(FastAPI, client.app).state.ledger
    assert ledger.balances().get(NODE_ID, 0.0) == 0.0

    with patch(
        "scheduler.api.openai.infer_once",
        new=AsyncMock(return_value={"response": "Paris."}),
    ):
        assert _complete(client, auth).status_code == 200

    assert ledger.balances()[NODE_ID] > 0.0


def test_a_host_is_credited_even_when_the_wall_clock_is_too_coarse_to_move(
    client: TestClient, auth: dict[str, str]
) -> None:
    """A fast request must still credit the host that served it.

    This is the Windows CI failure, reproduced on any platform. Duration was
    measured with `time.time()` -- a WALL clock, which is both coarse (~15ms on
    Windows) and non-monotonic (an NTP step mid-request can make the difference
    negative, which `max(0.0, ...)` then silently floors to zero). Elapsed time
    belongs to `time.perf_counter()`.

    The defect is in shipped code, not in the test: the Windows leg is simply the
    only one whose clock is coarse enough to reveal it. A host fast enough to
    serve a request inside one tick was credited nothing on every platform.
    """
    ledger = cast(FastAPI, client.app).state.ledger
    assert ledger.balances().get(NODE_ID, 0.0) == 0.0

    with (
        patch("scheduler.api.openai.time", _FrozenWallClock()),
        patch(
            "scheduler.api.openai.infer_once",
            new=AsyncMock(return_value={"response": "Paris."}),
        ),
    ):
        assert _complete(client, auth).status_code == 200

    assert ledger.balances()[NODE_ID] > 0.0, (
        "the serving host was credited 0.0 because the wall clock did not tick "
        "during the request -- elapsed time must be measured with a monotonic "
        "clock (time.perf_counter). See specs/ci-green-on-windows.md."
    )


def test_the_recorded_duration_survives_a_frozen_wall_clock(
    client: TestClient, auth: dict[str, str]
) -> None:
    """The metering record's duration must come from the monotonic clock too.

    Asserted separately from the balance because they are two different readers
    of the same measurement: a host's dashboard shows the duration, and the
    ledger multiplies by it. Both were reading a wall clock.
    """
    with (
        patch("scheduler.api.openai.time", _FrozenWallClock()),
        patch(
            "scheduler.api.openai.infer_once",
            new=AsyncMock(return_value={"response": "Paris."}),
        ),
    ):
        assert _complete(client, auth).status_code == 200

    records = cast(FastAPI, client.app).state.usage_meter.recent()
    assert len(records) == 1
    assert records[0].duration_seconds > 0.0, (
        "duration_seconds is 0.0 under a frozen wall clock -- it is being "
        "measured with time.time() rather than time.perf_counter()"
    )


def test_a_failed_dispatch_credits_nobody(client: TestClient, auth: dict[str, str]) -> None:
    """Crediting a failed request would pay a node for returning an error.

    That is precisely the incentive `docs/decisions/D1-execution-integrity.md` exists
    to avoid creating, so it gets its own test rather than being left implicit in the
    `succeeded` flag.
    """
    from scheduler.core.node_dispatch import NodeDispatchError

    with patch(
        "scheduler.api.openai.infer_once",
        new=AsyncMock(side_effect=NodeDispatchError(status=502, detail="node exploded")),
    ):
        assert _complete(client, auth).status_code == 502

    assert cast(FastAPI, client.app).state.ledger.balances().get(NODE_ID, 0.0) == 0.0

    # The failure must also be RECORDED, not merely uncredited. Asserting only the
    # zero balance let a mutation removing the `and succeeded` guard survive, because
    # nothing was metered on this path at all -- the request raised before reaching
    # the meter, so `UsageRecord.succeeded=False` was documented but unreachable.
    records = cast(FastAPI, client.app).state.usage_meter.recent()
    assert len(records) == 1, "a failed dispatch must still be metered"
    assert records[0].succeeded is False
    assert records[0].node_id == NODE_ID
    assert records[0].completion_tokens == 0


def test_a_streamed_request_is_metered_when_the_stream_ends(
    client: TestClient, auth: dict[str, str]
) -> None:
    """Streaming has no return statement to hang accounting on.

    The response has already started by the time anything is known, so the record is
    written in a `finally` around the generator. Without that, every streamed
    request -- the default for a chat UI -- would be invisible to metering and to
    the ledger.
    """

    async def _fake_stream() -> AsyncIterator[str]:
        for token in ("Paris", " is", " the", " capital"):
            yield token

    with patch(
        "scheduler.api.openai.open_inference_stream",
        new=AsyncMock(return_value=_fake_stream()),
    ):
        response = _complete(client, auth, stream=True)
        assert response.status_code == 200
        body = response.text

    assert "Paris" in body

    records = cast(FastAPI, client.app).state.usage_meter.recent()
    assert len(records) == 1
    assert records[0].node_id == NODE_ID
    assert records[0].succeeded is True
    assert cast(FastAPI, client.app).state.ledger.balances()[NODE_ID] > 0.0

    # The count must come from the GENERATED TEXT, not from the SSE frames wrapping
    # it. "Paris is the capital" is 20 characters, so ~5 tokens at this estimator's
    # 4-chars-per-token heuristic. Each frame adds a JSON envelope carrying the
    # request id, the model name and the chunk scaffolding -- measuring those
    # inflated the figure by more than an order of magnitude, and billed a host's
    # dashboard for the protocol rather than for the work.
    generated = "Paris is the capital"
    assert records[0].completion_tokens > 0
    assert records[0].completion_tokens <= len(generated), (
        f"completion_tokens={records[0].completion_tokens} exceeds the character "
        f"count of the generated text ({len(generated)}) -- the SSE framing is "
        f"being counted as output"
    )


def test_metering_failure_does_not_fail_the_request(
    client: TestClient, auth: dict[str, str]
) -> None:
    """A broken accounting system must not turn a good completion into a 500.

    The requester already has their tokens; the honest failure mode is a gap in the
    record, logged loudly. This is the behaviour that keeps a metering bug from
    becoming an outage.
    """
    cast(FastAPI, client.app).state.usage_meter.record = AsyncMock(
        side_effect=RuntimeError("disk full")
    )

    with patch(
        "scheduler.api.openai.infer_once",
        new=AsyncMock(return_value={"response": "Paris."}),
    ):
        response = _complete(client, auth)

    assert response.status_code == 200
    assert "Paris" in response.text
    # Otherwise this passes for a gateway that never meters at all (M-197080c980).
    cast(FastAPI, client.app).state.usage_meter.record.assert_awaited_once()


def test_a_hosts_totals_are_reported_for_their_node_only(
    client: TestClient, auth: dict[str, str]
) -> None:
    """ROADMAP 3.4 reads this. A host must not see another host's numbers."""
    with patch(
        "scheduler.api.openai.infer_once",
        new=AsyncMock(return_value={"response": "Paris."}),
    ):
        _complete(client, auth)

    meter = cast(FastAPI, client.app).state.usage_meter
    assert meter.totals_for_node(NODE_ID)["requests"] == 1.0
    assert meter.totals_for_node("some-other-node")["requests"] == 0.0


# --- the read side (3.4, 4.2) ----------------------------------------------


def test_usage_endpoints_require_a_credential(client: TestClient) -> None:
    """Usage records name tenants and nodes, so none of this is public."""
    for path in ("/usage", f"/nodes/{NODE_ID}/usage", "/metrics"):
        assert client.get(path).status_code == 401, path


def test_a_host_sees_contributed_never_earned(client: TestClient, auth: dict[str, str]) -> None:
    """D2 cut redemption, so the dashboard must not promise earnings.

    Asserted on the response keys rather than on prose, because the wording is the
    product decision: `credits_earned` would be a claim the project has explicitly
    declined to make.
    """
    with patch(
        "scheduler.api.openai.infer_once",
        new=AsyncMock(return_value={"response": "Paris."}),
    ):
        _complete(client, auth)

    body = client.get(f"/nodes/{NODE_ID}/usage", headers=OPERATOR_READ).json()

    assert "credits_contributed" in body
    assert "credits_earned" not in body
    assert body["credits_are_redeemable"] is False
    assert body["credits_contributed"] > 0


def test_usage_responses_state_that_their_totals_are_windowed(
    client: TestClient, auth: dict[str, str]
) -> None:
    """A counter read as all-time that silently resets when the buffer wraps is worse
    than no counter, so every windowed figure is labelled at the point of use."""
    fleet = client.get("/usage", headers=OPERATOR_READ).json()
    assert fleet["window"] == "recent"
    assert fleet["window_size"] == cast(FastAPI, client.app).state.usage_meter.MAX_RECENT

    metrics = client.get("/metrics", headers=OPERATOR_READ).json()
    assert metrics["window"] == "recent"
    assert "not since process start" in metrics["note"]


def test_metrics_reports_the_failure_ratio_an_operator_watches(
    client: TestClient, auth: dict[str, str]
) -> None:
    """ROADMAP 4.2's aggregation half: something other than CI can now notice breakage."""
    from scheduler.core.node_dispatch import NodeDispatchError

    with patch(
        "scheduler.api.openai.infer_once",
        new=AsyncMock(return_value={"response": "Paris."}),
    ):
        _complete(client, auth)
    with patch(
        "scheduler.api.openai.infer_once",
        new=AsyncMock(side_effect=NodeDispatchError(status=502, detail="down")),
    ):
        _complete(client, auth)

    body = client.get("/metrics", headers=OPERATOR_READ).json()

    assert body["requests_in_window"] == 2
    assert body["requests_failed_in_window"] == 1
    assert body["failure_ratio_in_window"] == 0.5
    assert body["requests_by_node_in_window"][NODE_ID] == 2


# --- clock hazards ---------------------------------------------------------

# Tombstone for `test_a_request_faster_than_the_clock_still_credits_the_host`,
# which asserted that a duration of exactly 0.0 still credits the host, because
# `time.monotonic()`'s ~15.6ms Windows granularity made a genuinely fast request
# measure 0.0 ("faster than I can measure" is not "took no time" -- two
# Windows-only CI failures). The gateway now measures with `time.perf_counter()`,
# whose resolution makes an exactly-0.0 real request unobservable, so exactly 0.0
# can only mean nothing was served -- and the opposite contract is pinned by
# `test_a_host_that_did_nothing_still_accrues_nothing` in test_cpu_host_contribution.py.
# The minimum-billable floor this test protected was removed with the clock that
# needed it; see `CreditLedger.record_host_contribution`.


async def test_a_negative_duration_cannot_reduce_a_balance() -> None:
    """Credits are monotonic. A clock going backwards must not claw them back.

    Guarded twice over -- the gateway measures with `time.monotonic()`, which cannot
    step backwards, and this clamps anything that reaches it anyway. Belt and braces
    because the failure is silent and the state is the one thing nothing else can
    reconstruct (ROADMAP 2.1).
    """
    from scheduler.core.credit_ledger import CreditLedger

    ledger = CreditLedger()
    await ledger.record_host_contribution("n1", vram_gb=24.0, duration_seconds=10.0)
    before = ledger.balances()["n1"]

    await ledger.record_host_contribution("n1", vram_gb=24.0, duration_seconds=-3600.0)

    # Exactly unchanged -- not merely "not lower". `>= before` would pass even if
    # the negative duration fell through to the minimum billable floor and paid
    # the host for time that was never served; the floor is for UNMEASURABLE
    # requests (exactly 0.0), never for measured-negative ones.
    assert ledger.balances()["n1"] == before


def test_the_gateway_measures_elapsed_time_with_a_monotonic_clock() -> None:
    """A wall clock can step backwards; an interval measured with one can be negative.

    Asserted on the source because the failure needs an NTP correction to reproduce,
    and a test that cannot run is not a guard. The clock is `time.perf_counter()`:
    monotonic like `monotonic()`, but with the high resolution whose absence forced
    a minimum-billable floor when the measurement used `time.monotonic()`. That
    floor is gone (see `CreditLedger.record_host_contribution`), so the clock must
    not quietly regress to a coarse one either.
    """
    import inspect

    from scheduler.api import openai

    source = inspect.getsource(openai.create_chat_completion)
    assert "time.perf_counter()" in source, "the gateway no longer uses a monotonic clock"
    assert "started_at = time.time()" not in source, (
        "elapsed time is being measured with a wall clock again"
    )
    assert "time.monotonic()" not in source, (
        "the gateway regressed to coarse `monotonic()`; its 15.6ms Windows "
        "granularity is what made fast requests unmeasurable"
    )
