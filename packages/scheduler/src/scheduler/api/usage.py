"""What a host's machine actually did (`/usage`, ROADMAP 3.4).

The dashboard showed live telemetry only -- CPU and VRAM gauges, a picture of a
moment. A host could see that their GPU was busy and had no way to learn what it had
served or what it had contributed. This is the read side of the metering added in 3.2.

**Language matters here and is not decoration.** These endpoints report credits
*contributed*, never *earned*. `docs/decisions/D2-economics.md` found the economics do
not close on consumer hardware, so credits are an accounting unit with no redemption
path -- and that is a decision, not a missing feature. A dashboard saying "earned"
would be making a promise the project has explicitly declined to make.

Guarded at the router level with the same fleet credential as the rest of the read
surface (ROADMAP 2.6). Usage records name tenants and nodes, so this is not public.
"""

from __future__ import annotations

from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from scheduler.api.auth import _matches, verify_auth_token, verify_operator_read

# Runtime imports, not TYPE_CHECKING. FastAPI and pydantic resolve annotations at
# runtime, and on Python 3.11/3.12 they are evaluated at definition time regardless.
# A TYPE_CHECKING-only name here is a NameError waiting for the right interpreter --
# see tests/test_runtime_annotations_resolve.py and the CI failure of 2026-08-09.
from scheduler.core.canary import CanaryVerifier
from scheduler.core.config import Settings, get_settings
from scheduler.core.credit_ledger import CreditLedger
from scheduler.core.metering import UsageMeter

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["usage"], dependencies=[Depends(verify_auth_token)])

# The dashboard reads below name tenants, nodes, balances and canary evidence, and
# since D9 every node holds the fleet token -- so they also need the operator's
# (decision D11; M-e46b9782dd, M-b410ca7d39, M-9522e4072b). `/metrics` too: its
# `requests_by_node_in_window` is per-node data, and its one caller,
# scripts/watch_scheduler.py, is the operator's tool and sends the operator token.
_OPERATOR = [Depends(verify_operator_read)]


def get_meter(request: Request) -> UsageMeter:
    """Retrieve the UsageMeter from application state."""
    meter: UsageMeter = request.app.state.usage_meter
    return meter


def get_ledger(request: Request) -> CreditLedger:
    """Retrieve the CreditLedger from application state."""
    ledger: CreditLedger = request.app.state.ledger
    return ledger


MeterDep = Annotated[UsageMeter, Depends(get_meter)]
LedgerDep = Annotated[CreditLedger, Depends(get_ledger)]


@router.get("/usage", dependencies=_OPERATOR)
async def list_recent_usage(meter: MeterDep, limit: int = 50) -> dict[str, Any]:
    """Recent served requests across the fleet, newest first.

    `window` is reported alongside the records because the in-memory tail is bounded
    (`UsageMeter.MAX_RECENT`). A caller that assumed this was all-time would draw a
    graph that silently flattens once the buffer wraps -- the store keeps the full
    history, this endpoint serves the tail, and the response says which it is.
    """
    limit = max(1, min(limit, meter.MAX_RECENT))
    records = meter.recent(limit=limit)
    return {
        "window": "recent",
        "window_size": meter.MAX_RECENT,
        "count": len(records),
        "records": [r.model_dump() for r in records],
        **meter.token_count_marker(),
    }


@router.get("/nodes/{node_id}/usage", dependencies=_OPERATOR)
async def node_usage(node_id: str, meter: MeterDep, ledger: LedgerDep) -> dict[str, Any]:
    """One host's own numbers: what their machine served, and what it contributed.

    The account balance is exact and all-time -- it comes from the ledger, which is
    persisted per event. The request totals are windowed, for the reason above. Both
    are returned together and labelled, rather than blended into one figure that
    would be right about one half and wrong about the other.
    """
    totals = meter.totals_for_node(node_id)
    account = ledger.peek_account(node_id)

    return {
        "node_id": node_id,
        # "contributed", not "earned". See the module docstring and D2.
        "credits_contributed": account.earned_credits,
        "credits_are_redeemable": False,
        "totals_window": "recent",
        "totals_window_size": meter.MAX_RECENT,
        "totals": totals,
        **meter.token_count_marker(node_id),
        "recent": [r.model_dump() for r in meter.recent(node_id=node_id, limit=25)],
    }


@router.get("/nodes/{node_id}/contribution")
async def node_contribution(
    node_id: str,
    request: Request,
    meter: MeterDep,
    ledger: LedgerDep,
    settings: Annotated[Settings, Depends(get_settings)],
    x_node_credential: Annotated[str | None, Header(alias="X-Node-Credential")] = None,
) -> dict[str, Any]:
    """A host's own figures, read with that host's own credential (decision D15).

    `/nodes/{node_id}/usage` above needs the operator token, which no host holds
    (D10), so a host's dashboard could never show what the host's machine had done.
    This is the narrow path D11 left room for: the caller's own record, keyed on
    `X-Node-Credential`. The router's fleet-token check still applies.

    An unknown node, a missing credential and a wrong one get the same 403, so the
    answer does not say which node ids exist. A node whose stored credential is the
    fleet token registered without one of its own (D9's legacy path); every node
    holds that value, so it proves nothing here and is refused.
    """
    stored = request.app.state.registry.get_node_token(node_id)
    is_own_credential = not _matches(stored, settings.network_auth_token)
    if not (is_own_credential and _matches(x_node_credential, stored)):
        logger.warning("contribution_read_refused", node_id=node_id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Reading a node's contribution needs that node's own X-Node-Credential. "
                "A node registered without one must re-register with "
                "NODE_NETWORK_AUTH_TOKEN set."
            ),
        )

    account = ledger.peek_account(node_id)
    return {
        "node_id": node_id,
        "credits_contributed": account.earned_credits,
        "credits_are_redeemable": False,
        "totals_window": "recent",
        "totals_window_size": meter.MAX_RECENT,
        "totals": meter.totals_for_node(node_id),
        **meter.token_count_marker(node_id),
        # Without the tenant: who sent a request is the operator's data, not the
        # host's. Everything else in a record is a count the host's machine produced.
        "recent": [
            r.model_dump(exclude={"tenant_id"}) for r in meter.recent(node_id=node_id, limit=25)
        ],
    }


@router.get("/nodes/canary", dependencies=_OPERATOR)
async def canary_status(request: Request) -> dict[str, Any]:
    """Which nodes have failed canary checks, and on what evidence (decision D1).

    A quarantined node stays registered and keeps heartbeating -- it is skipped by
    the matchmaker, not removed from the registry -- so this is where an operator
    finds out that a host in their own fleet is returning text no model produced.
    Without it the only signal is a log line nobody is watching for.

    Read the numbers with D1's limits in mind: passing proves a node is running *a*
    model, not *the* model it advertised. See `docs/PREMISES.md` P4.
    """
    verifier: CanaryVerifier | None = getattr(request.app.state, "canary", None)
    if verifier is None:
        return {"enabled": False, "nodes": {}}

    summary = verifier.summary()
    return {
        "enabled": True,
        "quarantined": sorted(k for k, v in summary.items() if v["quarantined"]),
        "nodes": summary,
        "proves": (
            "that a node is running a model at all -- not that it ran the model it "
            "advertised. See docs/decisions/D1-execution-integrity.md."
        ),
    }


@router.get("/metrics", dependencies=_OPERATOR)
async def metrics(request: Request, meter: MeterDep) -> dict[str, Any]:
    """Aggregate counters for an operator or a scrape (ROADMAP 4.2).

    4.2 says: "Structured logs exist; no aggregation, no alerting. You currently
    learn something broke by reading CI." This is the aggregation half. Alerting is
    not here and is not pretended: something outside this process has to poll and
    decide, and shipping a half-built alerter would be worse than shipping none.

    **JSON rather than Prometheus text format.** A Prometheus exposition endpoint
    implies a scrape contract -- metric naming, label cardinality, HELP/TYPE lines --
    and getting that subtly wrong is harder to notice than not having it. This is a
    small, honest surface that says what it counts. Adopting Prometheus later is a
    serialiser change, not a redesign.

    Windowed over the meter's in-memory tail, which the response states rather than
    implies. Same reasoning as `/usage`: a counter presented as all-time that silently
    resets when a buffer wraps is worse than no counter.
    """
    records = meter.recent(limit=meter.MAX_RECENT)
    registry = request.app.state.registry
    nodes = await registry.list()

    failed = sum(1 for r in records if not r.succeeded)
    by_node: dict[str, int] = {}
    for record in records:
        by_node[record.node_id] = by_node.get(record.node_id, 0) + 1

    return {
        "window": "recent",
        "window_size": meter.MAX_RECENT,
        "nodes_registered": len(nodes),
        "requests_in_window": len(records),
        "requests_failed_in_window": failed,
        # The number an operator actually watches. Reported as a fraction of the
        # window rather than as a rate per second: the window is a request count,
        # not a time interval, so a per-second figure would be invented.
        "failure_ratio_in_window": (failed / len(records)) if records else 0.0,
        "prompt_tokens_in_window": sum(r.prompt_tokens for r in records),
        "completion_tokens_in_window": sum(r.completion_tokens for r in records),
        "requests_by_node_in_window": by_node,
        **meter.token_count_marker(),
        # Named so nobody reads the block above as lifetime totals.
        "note": (
            "All counters are over the most recent window_size requests held in "
            "memory, not since process start. The store holds full history."
        ),
    }
