"""What the Scheduler tells a stranger (ROADMAP 2.6).

Most of the API answered anyone who could reach it, including `/nodes/telemetry`,
which returns live decrypted metrics for the entire fleet -- the same data ROADMAP
2.7 had just spent a protocol change protecting in transit.

The last test in this file is the one with lasting value: every gap fixed here
existed because a route was added without anyone asking what guarded it, and a
table in a spec cannot notice the next one.

See specs/authenticate-the-read-surface.md.
"""

import importlib
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import APIRouter, Depends, FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from scheduler.api.auth import verify_auth_token
from scheduler.core.config import Settings, get_settings
from scheduler.main import create_app
from scheduler.models.node import GPUInfo, Node

TOKEN = "network-token-for-tests"
OPERATOR = "operator-token-for-tests"
# Decision D11 made these operator reads: the fleet token still has to be presented,
# and the operator token too. test_dashboard_reads_need_operator.py covers the 403s.
OPERATOR_READS = {
    "/nodes",
    "/nodes/node-1",
    "/nodes/canary",
    "/nodes/telemetry",
    "/nodes/node-1/telemetry",
    "/status",
}

# Every route that must carry an operator guard (D10 issuance, D11 dashboard reads),
# pinned so that downgrading one to the fleet token alone fails
# `test_operator_routes_keep_the_operator_guard`. DELETE /nodes/{node_id} is not here:
# it accepts the node's own credential OR the operator token in its body (D10), so it
# has no dependency to pin; tests/api/test_unregister_needs_identity.py covers it.
OPERATOR_GUARDS = {"verify_operator_read", "verify_operator"}
OPERATOR_GUARDED = {
    ("GET", "/status"),
    ("GET", "/nodes"),
    ("GET", "/nodes/{node_id}"),
    ("GET", "/nodes/telemetry"),
    ("GET", "/nodes/{node_id}/telemetry"),
    ("GET", "/usage"),
    ("GET", "/nodes/{node_id}/usage"),
    ("GET", "/nodes/canary"),
    ("GET", "/metrics"),
    ("POST", "/v1/credentials"),
}

# Routes that answer without a credential, ON PURPOSE. Anything unguarded and not
# on this list fails `test_no_route_is_unauthenticated_by_accident`.
DELIBERATELY_PUBLIC = {
    # Liveness and readiness probes. Render calls these with no credential, and a
    # health check that needs a secret reports "unhealthy" when the secret is wrong.
    ("GET", "/health"),
    ("GET", "/health/ready"),
    # /v1/models and /v1/models/{model_id} were HERE until ROADMAP C10, on the 2.6
    # argument that "a marketplace should let a developer see what is servable before
    # obtaining a credential". Stage D removed the marketplace: D1 made this
    # invite-only and D8 made it a self-hosted control plane, so the anonymous
    # developer that justified the exception does not exist. The disclosure did not
    # change; the benefit did.
}

# FastAPI's default documentation routes (/openapi.json, /docs, /docs/oauth2-redirect,
# /redoc) were listed here as UNDECIDED until 2026-11-22, when they were turned off by
# default (specs/scheduler-api-docs-off-by-default.md). SCHEDULER_API_DOCS=true turns
# them on for local development; create_app() here builds the default, so they are not
# mounted and need no entry.

GUARDED_READS = [
    "/nodes",
    "/nodes/node-1",
    "/nodes/canary",
    "/nodes/telemetry",
    "/nodes/node-1/telemetry",
    "/status",
]


@pytest.fixture
def settings() -> Settings:
    return Settings(network_auth_token=TOKEN, operator_token=OPERATOR)


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


@pytest.fixture
def client_with_node(client: TestClient) -> TestClient:
    """A client whose registry holds one node, so 200s are reachable."""
    node = Node(
        node_id="node-1",
        hostname="node-1.local",
        ip_address="127.0.0.1",
        region="us-east",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=16,
        ram_total_gb=64.0,
        available_models=["llama3"],
    )
    response = client.post(
        "/nodes/register", json=node.model_dump(), headers={"X-Network-Auth-Token": TOKEN}
    )
    assert response.status_code == 201
    cast(FastAPI, client.app).state.registry._telemetry["node-1"] = {"cpu_utilization": 12.0}
    return client


# --- the fleet is no longer public ------------------------------------------


@pytest.mark.parametrize("path", GUARDED_READS)
def test_a_fleet_read_without_a_credential_is_refused(
    client_with_node: TestClient, path: str
) -> None:
    """Hostnames, addresses, GPU models, catalogues and live metrics.

    Their siblings in the same routers -- register, update-models, unregister --
    were already guarded. Three protected routes and two open ones in one file is
    not a policy, it is an oversight with a pattern.
    """
    assert client_with_node.get(path).status_code == 401


@pytest.mark.parametrize("presented", ["not-the-fleet-token", ""])
@pytest.mark.parametrize("path", GUARDED_READS)
def test_a_fleet_read_with_a_wrong_or_empty_credential_is_refused(
    client_with_node: TestClient, path: str, presented: str
) -> None:
    """Absent is not the only wrong answer (M-44cb0736b1).

    A guard that checked only for the header's presence passed the test above. The
    operator token, where the route needs one, is the right one, so the refusal is
    the fleet token's.
    """
    headers = {"X-Network-Auth-Token": presented}
    if path in OPERATOR_READS:
        headers["X-Operator-Token"] = OPERATOR
    assert client_with_node.get(path, headers=headers).status_code == 401


@pytest.mark.parametrize("path", GUARDED_READS)
def test_the_same_read_works_with_a_credential(client_with_node: TestClient, path: str) -> None:
    """Closing a route is only correct if the legitimate caller still gets through."""
    headers = {"X-Network-Auth-Token": TOKEN}
    if path in OPERATOR_READS:
        headers["X-Operator-Token"] = OPERATOR
    response = client_with_node.get(path, headers=headers)

    assert response.status_code == 200


def test_fleet_telemetry_is_the_one_that_mattered_most(client_with_node: TestClient) -> None:
    """`/nodes/telemetry` returns the whole `_telemetry` dict for every node.

    ROADMAP 2.6's own line did not mention it. Authenticating the mesh so that only
    a node can report its own metrics, while serving those same metrics to anyone
    over HTTP, would have been half a fix.
    """
    refused = client_with_node.get("/nodes/telemetry")
    allowed = client_with_node.get(
        "/nodes/telemetry", headers={"X-Network-Auth-Token": TOKEN, "X-Operator-Token": OPERATOR}
    )

    assert refused.status_code == 401
    assert allowed.json()["node-1"]["cpu_utilization"] == 12.0


def test_the_autonomous_orchestrator_and_its_webhook_are_gone() -> None:
    """ROADMAP 2.10. Both were deleted rather than made honest.

    `AutonomousOrchestrator.execute_mission` returned `verification_passed=True` and
    a PR body reading "Closed-loop tri-factor verification (pytest, ruff, mypy)
    passed cleanly" -- for a stub that formatted strings and ran none of them. Its
    only caller was `POST /v1/webhooks/github`, which `create_app` never mounted.

    The prior question was whether either belonged in v1 at all, and ROADMAP's own
    "deliberately not in v1" list already answered it: the autonomous agent
    orchestrator is on that list. So the fix was deletion, not a truthful stub.
    Making the claim accurate would have left ~170 lines of unreachable code whose
    purpose is a feature this product has decided not to have.

    This test is the ratchet: it fails if either module comes back.
    """
    for module in (
        "scheduler.core.autonomous_orchestrator",
        "scheduler.api.webhooks",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(module)

    # Through the inventory, not `create_app().routes`: that list holds only the docs
    # routes and the included-router wrappers, so a webhook route mounted through
    # any router was invisible to it (M-b788e4e2cf).
    assert not any(path.startswith("/v1/webhooks") for _, path, _ in _mounted_routes(create_app()))


# --- what stays public, and why ---------------------------------------------


@pytest.mark.parametrize("path", ["/health", "/health/ready"])
def test_probes_still_answer_without_a_credential(client: TestClient, path: str) -> None:
    """Deliberate. A probe that needs a secret reports unhealthy when it is wrong.

    Readiness also needs a mesh session, which only the lifespan opens; one is
    stood in here so the 200 is about the credential and nothing else.
    """
    cast(FastAPI, client.app).state.zenoh_router = SimpleNamespace(session=object())
    assert client.get(path).status_code == 200


def test_model_discovery_is_now_authenticated(client_with_node: TestClient) -> None:
    """REVERSED by ROADMAP C10, in exactly the way the previous version asked for.

    This test used to assert `/v1/models` answers 200 with no credential, on the 2.6
    judgement that "the product is a marketplace" and a developer should be able to
    see what is servable before obtaining one. It closed with: *if that judgement is
    ever reversed, this test is what has to be changed on purpose.* This is that
    change.

    Stage D removed the premise rather than the reasoning. D1 made this an
    invite-only trusted-host network and D8 made it a self-hosted control plane for
    hardware you already own, so the anonymous developer the exception existed for
    does not exist: anyone who should see the catalogue already holds a credential
    from the operator.

    Note what did NOT change -- the disclosure is still model names only, never which
    node has what. The exception was reasonable when it was made; its benefit went
    away and its cost did not.
    """
    assert client_with_node.get("/v1/models").status_code == 401
    assert client_with_node.get("/v1/models/llama3").status_code == 401

    allowed = client_with_node.get("/v1/models", headers={"X-Network-Auth-Token": TOKEN})
    assert allowed.status_code == 200
    assert [m["id"] for m in allowed.json()["data"]] == ["llama3"]


# --- the ratchet ------------------------------------------------------------


def _guard_names(dependencies: object) -> set[str]:
    """Names of the auth guards among `include_router(dependencies=...)` entries."""
    names = set()
    for dep in dependencies or []:  # type: ignore[attr-defined]
        name = getattr(getattr(dep, "dependency", None), "__name__", "")
        if name in {"verify_auth_token", "verify_jwt"} | OPERATOR_GUARDS:
            names.add(name)
    return names


def _guards_of(dependant: object) -> set[str]:
    """Auth dependencies anywhere in a route's dependency tree.

    Module-level rather than a closure inside the walk loop: defining it in the loop
    made it bind a loop variable (ruff B023), which is the shape of bug where a
    later refactor silently collects the wrong route's guards.
    """
    guards: set[str] = set()
    for sub in getattr(dependant, "dependencies", []):
        name = getattr(getattr(sub, "call", None), "__name__", "")
        # `verify_requester_or_fleet` is a guard in its own right: it requires a valid
        # requester JWT or the fleet token and has no open branch. Its behaviour is
        # pinned by test_models_accept_requester_credential.py.
        if (
            name
            in {"verify_auth_token", "verify_jwt", "verify_requester_or_fleet"} | OPERATOR_GUARDS
        ):
            guards.add(name)
        guards |= _guards_of(sub)
    return guards


def _mounted_routes(app: object) -> list[tuple[str, str, set[str]]]:
    """Return (method, path, guards) for every route reachable from `app`.

    FastAPI 0.141 keeps included routers as `_IncludedRouter` wrappers rather than
    flattening them into `app.routes`, so a naive walk over `app.routes` finds only
    the four default docs routes. The first version of this test did exactly that,
    found nothing, and PASSED -- an inventory test that inventories nothing is worse
    than no test, because it reads like coverage. Hence `original_router`, and hence
    the sanity assertion in the caller.

    The wrapper's own `include_context` carries the include-level `prefix` and
    `dependencies`, which the inner routes do not: both are carried down, or a
    prefixed route is checked against the wrong path and an include-level guard is
    missed (M-229f61d9f9). A route with no dependency tree (a Starlette `Route` or
    `Mount`) is reported with no guards rather than skipped (M-cd377f2724), and a
    websocket route, which has no `methods`, is reported as `WEBSOCKET`
    (M-e982550ed8).
    """
    collected: list[tuple[str, str, set[str]]] = []

    def walk_routes(routes: object, prefix: str, inherited: set[str]) -> None:
        for route in routes or []:  # type: ignore[attr-defined]
            inner = getattr(route, "original_router", None)
            if inner is not None:
                context = getattr(route, "include_context", None)
                walk_routes(
                    getattr(inner, "routes", []),
                    prefix + getattr(context, "prefix", ""),
                    inherited | _guard_names(getattr(context, "dependencies", [])),
                )
                continue

            path = prefix + (getattr(route, "path", None) or repr(route))
            dependant = getattr(route, "dependant", None)
            guards = inherited | (_guards_of(dependant) if dependant is not None else set())
            methods = getattr(route, "methods", None)
            if methods is None:
                methods = {"WEBSOCKET"} if "WebSocket" in type(route).__name__ else {"ANY"}
            for method in set(methods) - {"HEAD", "OPTIONS"}:
                collected.append((method, path, guards))

    walk_routes(getattr(app, "routes", []), "", set())
    return collected


def test_the_inventory_sees_prefixes_include_guards_websockets_and_bare_routes() -> None:
    """Guards the walk itself against the four shapes it used to get wrong."""
    router = APIRouter()

    @router.get("/inner")
    def inner() -> dict[str, str]:
        return {}

    async def socket(websocket: WebSocket) -> None:
        await websocket.close()

    def bare(request: Request) -> PlainTextResponse:
        return PlainTextResponse("")

    app = FastAPI()
    app.include_router(router, prefix="/outer", dependencies=[Depends(verify_auth_token)])
    app.add_api_websocket_route("/socket", socket)
    app.add_route("/bare", bare)

    found = {(m, p): g for m, p, g in _mounted_routes(app)}
    assert found[("GET", "/outer/inner")] == {"verify_auth_token"}
    assert found[("WEBSOCKET", "/socket")] == set()
    assert found[("GET", "/bare")] == set()


def test_the_route_inventory_actually_finds_routes() -> None:
    """Guards the guard. Without this, a FastAPI internals change silently
    turns the ratchet below into a no-op that always passes -- which is exactly
    what happened when this file was first written.
    """
    found = {(m, p) for m, p, _ in _mounted_routes(create_app())}

    assert ("GET", "/nodes") in found, f"route inventory looks broken; found {sorted(found)}"
    assert ("POST", "/v1/chat/completions") in found
    assert len(found) > 10


def test_no_route_is_unauthenticated_by_accident() -> None:
    """Every gap fixed here existed because nobody asked what guarded a new route.

    A list in a spec cannot notice the next one. This walks the real dependency
    tree of every mounted route and fails if an unguarded one appears that is not
    on `DELIBERATELY_PUBLIC` -- so adding a public route becomes a decision someone
    writes down, rather than a default nobody sees.
    """
    unguarded = sorted(
        (m, p)
        for m, p, guards in _mounted_routes(create_app())
        if not guards and (m, p) not in DELIBERATELY_PUBLIC
    )

    assert not unguarded, (
        "These routes take no authentication dependency and are not on the "
        f"DELIBERATELY_PUBLIC allowlist: {unguarded}. Either guard them, or add "
        "them to the allowlist with a comment saying why they are public."
    )


def test_every_allowlist_entry_is_a_live_unguarded_route() -> None:
    """An allowlist entry for a route that no longer exists is a standing pre-approval.

    The ratchet above only reads the allowlists as exemptions, so a route removed (or
    given a guard) left its entry behind, silently waiting to exempt whatever is next
    mounted at that path. Every entry must name a route the app serves today and
    that is still unguarded; otherwise the entry is stale and must be deleted.
    """
    unguarded = {(m, p) for m, p, guards in _mounted_routes(create_app()) if not guards}
    stale = sorted(DELIBERATELY_PUBLIC - unguarded)

    assert not stale, (
        f"allowlisted routes that are no longer served unguarded: {stale}. "
        "Delete the entries; an exemption must name a route that exists."
    )


def test_operator_routes_keep_the_operator_guard() -> None:
    """The unguarded-route ratchet above cannot see a downgrade.

    A route moved from `verify_operator_read` back to `verify_auth_token` alone is
    still "guarded", so that ratchet passes -- while every node, each holding the
    fleet token (D9), can read it again. This pins the operator routes exactly: one
    losing its operator guard fails, and so does a new operator route nobody listed.
    Each must also keep the fleet token, which the operator token does not replace.
    """
    routes = _mounted_routes(create_app())
    operator_guarded = {(m, p) for m, p, guards in routes if guards & OPERATOR_GUARDS}

    assert operator_guarded == OPERATOR_GUARDED, (
        f"missing an operator guard: {sorted(OPERATOR_GUARDED - operator_guarded)}; "
        f"operator-guarded but not pinned: {sorted(operator_guarded - OPERATOR_GUARDED)}"
    )
    for method, path, guards in routes:
        if (method, path) in OPERATOR_GUARDED:
            assert "verify_auth_token" in guards, f"{method} {path} dropped the fleet token"
