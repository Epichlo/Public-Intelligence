"""FastAPI application factory and lifespan management."""

import argparse
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
import zenoh
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from scheduler import __version__
from scheduler.api.auth import warn_if_auth_disabled
from scheduler.api.batch import router as batch_router
from scheduler.api.credentials import router as credentials_router
from scheduler.api.errors import install_openai_error_handlers
from scheduler.api.health import router as health_router
from scheduler.api.heartbeat import router as heartbeat_router
from scheduler.api.ingress import router as ingress_router
from scheduler.api.nodes import router as nodes_router
from scheduler.api.openai import router as openai_router
from scheduler.api.schedule import router as schedule_router
from scheduler.api.telemetry import router as telemetry_router
from scheduler.api.usage import router as usage_router
from scheduler.core.canary import CanaryProber, CanaryVerifier
from scheduler.core.config import Settings, get_settings
from scheduler.core.credit_ledger import CreditLedger
from scheduler.core.invites import InviteRegistry
from scheduler.core.logging import setup_logging
from scheduler.core.mesh_inference_client import MeshInferenceClient
from scheduler.core.metering import UsageMeter
from scheduler.core.rate_limiter import TokenBucketLimiter
from scheduler.core.zenoh_router import ZenohRouter
from scheduler.persistence import SchedulerStore, SQLiteStore
from scheduler.registry.node_registry import NodeRegistry

logger = structlog.stdlib.get_logger()


def build_rate_limiter() -> TokenBucketLimiter:
    """Build the limiter the deployed Scheduler runs with, from settings.

    Same split as `build_store`: settings are read here, at the module bottom, and
    never inside `create_app`, so the test suite's limits cannot be changed by an
    ambient `.env`. Before ROADMAP C5 the limits were constructor defaults and an
    operator had no way to reach them at all.
    """
    settings = get_settings()
    return TokenBucketLimiter(
        capacity=settings.rate_limit_capacity,
        refill_rate=settings.rate_limit_refill_per_second,
    )


def build_store() -> SchedulerStore | None:
    """Build the durable store the deployed Scheduler runs with, if configured.

    This is the **only** place settings decide whether persistence is on.
    `create_app()` deliberately does not consult them, so a `SCHEDULER_DATABASE_PATH`
    sitting in a developer's `.env` cannot silently point the whole test suite at
    one shared database. Tests that want persistence pass a store explicitly.
    """
    settings = get_settings()
    if not settings.database_path:
        # Reachable only by an operator explicitly setting SCHEDULER_DATABASE_PATH=""
        # since ROADMAP C3 turned persistence on. Loud, because the thing lost is the
        # thing nothing else can reconstruct: a node re-registers itself after a 404
        # heartbeat (1.6), but no one but this process ever knew a credit balance.
        logger.warning(
            "persistence_disabled",
            detail=(
                "SCHEDULER_DATABASE_PATH is empty. Every restart loses all credit "
                "balances and the node registry. Unset it to use the default file."
            ),
        )
        return None
    return SQLiteStore(settings.database_path)


def warn_if_api_docs_enabled(app: FastAPI) -> None:
    """Say loudly, at startup, that the schema and docs routes are being served.

    They answer without a credential. Off by default; `SCHEDULER_API_DOCS=true` is
    for local development (specs/scheduler-api-docs-off-by-default.md).
    """
    if getattr(app.state, "api_docs", False):
        logger.warning(
            "api_docs_enabled",
            detail=(
                "SCHEDULER_API_DOCS is on, so /openapi.json, /docs and /redoc answer "
                "anyone without a credential. Turn it off outside local development."
            ),
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan: startup and shutdown hooks."""
    settings = get_settings()
    setup_logging(settings.log_level)

    # Before anything can be served, and before the mesh is joined: a node that
    # arrives on the mesh must find a registry that already knows the fleet, or the
    # first heartbeat would 404 and send a node that never went away round the
    # re-registration loop.
    store = app.state.store
    await app.state.registry.load()
    await app.state.ledger.load()
    await app.state.usage_meter.load()
    await app.state.invites.load()
    # Loudly, after loading, so an operator running with admission off cannot
    # be in that state without being told.
    app.state.invites.warn_if_open()
    # Same rule for the fleet token: it now fails closed when unset, so an
    # operator whose nodes are all answering 401 must be able to learn why
    # from this boot's log rather than from guessing.
    warn_if_auth_disabled(settings)
    warn_if_api_docs_enabled(app)

    logger.info(
        "scheduler_started",
        version=__version__,
        environment=settings.environment.value,
        persistence_enabled=store is not None,
        # The resolved path, in the logs, because prose about where state lives goes
        # stale and a log line from this boot cannot.
        persistence_path=str(getattr(store, "path", "")) or None,
    )

    # Initialize and start ZenohRouter
    zenoh_config = zenoh.Config()
    if settings.zenoh_listen_endpoints:
        zenoh_config.insert_json5("listen/endpoints", json.dumps(settings.zenoh_listen_endpoints))
        zenoh_config.insert_json5("mode", '"router"')
    if settings.zenoh_peer_endpoints:
        zenoh_config.insert_json5("connect/endpoints", json.dumps(settings.zenoh_peer_endpoints))
    if not settings.zenoh_multicast_scouting:
        zenoh_config.insert_json5("scouting/multicast/enabled", "false")

    zenoh_router = ZenohRouter(app.state.registry, config=zenoh_config, settings=settings)
    zenoh_router.start()
    app.state.zenoh_router = zenoh_router

    # Decision D1's dispatch half: without a live probe, `CanaryVerifier.record`
    # is reachable only from tests and quarantine can structurally never flip.
    # The prober reuses the ordinary dispatch path (mesh when the node has been
    # seen there, HTTP otherwise), so it verifies the road real completions take.
    canary_mesh_client = None
    router_session = getattr(zenoh_router, "session", None)
    if router_session is not None:
        canary_mesh_client = MeshInferenceClient(
            router_session,
            timeout=settings.mesh_inference_timeout_seconds,
            first_reply_timeout=settings.mesh_inference_first_reply_timeout_seconds,
        )
    canary_prober = CanaryProber(
        app.state.registry,
        app.state.canary,
        settings=settings,
        mesh_client=canary_mesh_client,
        interval=settings.canary_check_interval_seconds,
    )
    canary_prober.start()
    app.state.canary_prober = canary_prober

    yield

    # Stop the canary prober BEFORE the mesh session it dispatches through.
    if hasattr(app.state, "canary_prober"):
        await app.state.canary_prober.stop()

    # Stop ZenohRouter on shutdown
    if hasattr(app.state, "zenoh_router"):
        app.state.zenoh_router.stop()

    if store is not None:
        await store.close()

    logger.info("scheduler_stopped")


def create_app(
    store: SchedulerStore | None = None,
    cors_origins: list[str] | None = None,
    rate_limiter: TokenBucketLimiter | None = None,
    jwt_public_key: str | None = None,
    jwt_public_key_secondary: str | None = None,
    api_docs: bool = False,
) -> FastAPI:
    """Create and configure the FastAPI application.

    Args:
        store: Durable state backend. `None` -- the default -- means in-memory
            only, and is what every existing test gets. The deployed app is built
            at the bottom of this module with `build_store()`; see its docstring
            for why the settings lookup lives there and not here.
        cors_origins: Browser origins allowed to read this service's responses
            cross-origin. `None` or empty installs no CORS middleware at all.
            Injected for the same reason `store` is: middleware is constructed
            here, at app-construction time, so a `dependency_overrides` entry would
            arrive too late to affect it and reading the environment here would let
            an ambient `.env` change what the test suite exercises.
        rate_limiter: Per-tenant token bucket. Injected for the same reason as the
            two above -- constructed here rather than resolved from settings, so the
            suite's limits do not depend on an ambient environment. The deployed app
            passes one built from settings at the bottom of this module.
        jwt_public_key: PEM key verifying requester JWTs. `None` means the gateway
            refuses every request -- there is no fallback key (ROADMAP C4).
        jwt_public_key_secondary: Second key accepted during rotation, as kid
            "secondary". Injected here for the same reason as everything above.
        api_docs: Serve `/openapi.json`, `/docs` and `/redoc`. Off by default: they
            answer without a credential (specs/scheduler-api-docs-off-by-default.md).
    """
    app = FastAPI(
        title="Public Intelligence Scheduler",
        description="Control plane for distributed AI infrastructure",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if api_docs else None,
        redoc_url="/redoc" if api_docs else None,
        openapi_url="/openapi.json" if api_docs else None,
    )
    app.state.api_docs = api_docs

    # `Settings` refuses `*`, and so does this: it is the function that installs
    # the middleware, and a caller building the app directly passed `["*"]` straight
    # through to reflected-origin credentials (M-72d4c320da, M-77b73a45b8).
    # A string is not a list of origins. Starlette tests `origin in allow_origins`,
    # which against one string is a substring match, and `"*"` was refused below
    # only because iterating it yields `"*"`. Refused by type, before either.
    if isinstance(cors_origins, str):
        msg = "cors_origins must be a list of origins, not a string"
        raise TypeError(msg)
    if cors_origins and any(origin.strip() == "*" for origin in cors_origins):
        msg = (
            "cors_origins must not contain '*': with credentials enabled Starlette "
            "does not send a wildcard, it reflects the caller's Origin back, allowing "
            "every origin individually. List the origins instead."
        )
        raise ValueError(msg)

    # No origins means the middleware is NOT installed, rather than installed with
    # an empty list. No CORS headers at all is the honest expression of "no
    # cross-origin access"; an empty allow_origins still answers preflights and
    # invites a reader to think something is configured.
    #
    # What was here before was `allow_origins=["*"]` with `allow_credentials=True`,
    # which does NOT send a wildcard -- Starlette reflects the caller's own Origin
    # and sets allow-credentials, so every origin on the internet could read these
    # responses. See specs/close-the-open-http-surface.md.
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            # Named rather than `*`: with an exact origin list a wildcard is far
            # less dangerous, but it leaves the next reader unable to tell which
            # was reasoned about. These are the three headers the API accepts.
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Network-Auth-Token"],
        )

    app.state.store = store
    app.state.registry = NodeRegistry(store=store)
    # Instantiated so its balances are durable and are loaded at startup. The
    # gateway credits it on every successful completion (`_meter` in api/openai.py).
    app.state.ledger = CreditLedger(store=store)
    # ROADMAP 3.2. Shares the store with the ledger deliberately: a usage record and
    # the credit it produced are the same event, and putting them in one database
    # means they cannot end up in two states after a crash.
    app.state.usage_meter = UsageMeter(store=store)
    # Decision D4. Admission is enforced only once a code exists; see
    # InviteRegistry.enforcing for why the fallback is open rather than closed.
    app.state.invites = InviteRegistry(store=store)
    # Decision D1. Deliberately NOT persisted: a quarantine verdict is an
    # observation about a process that died with the Scheduler, and 2.1's rule
    # is to persist facts rather than observations. Restoring one would keep a
    # node out of the fleet on evidence about a run that has ended.
    app.state.canary = CanaryVerifier()
    app.state.rate_limiter = rate_limiter or TokenBucketLimiter()
    app.state.jwt_public_key = jwt_public_key
    app.state.jwt_public_key_secondary = jwt_public_key_secondary

    from scheduler.core.engine import SchedulingEngine
    from scheduler.core.matchmaker import CapabilityMatchmaker

    strategy = CapabilityMatchmaker(app.state.registry, canary=app.state.canary)
    app.state.scheduling_engine = SchedulingEngine(app.state.registry, strategy)

    install_openai_error_handlers(app)

    app.include_router(health_router)
    app.include_router(telemetry_router)
    # The usage router owns literal node-scoped routes (`GET /nodes/canary`,
    # `GET /nodes/{node_id}/usage`). Starlette matches in registration order, so
    # it must be included BEFORE nodes_router or the dynamic
    # `GET /nodes/{node_id}` swallows "canary" as a node id and answers a
    # permanent 404. Same reason telemetry_router sits above it.
    app.include_router(usage_router)
    app.include_router(nodes_router)
    app.include_router(heartbeat_router)
    app.include_router(schedule_router)
    app.include_router(ingress_router)
    app.include_router(openai_router)
    app.include_router(batch_router)
    app.include_router(credentials_router)

    return app


def resolve_public_key(value: str | None, path: str | None, setting: str) -> str | None:
    """The PEM that verifies requester JWTs, from its value or its file.

    `setting` is the value form's environment name; the path form is `{setting}_PATH`
    or, for the secondary key, `SCHEDULER_JWT_PUBLIC_KEY_PATH_SECONDARY`.

    Neither set returns None and the gateway refuses everyone (ROADMAP C4). A path
    that is set and cannot be read is different: the operator configured a key, so
    starting with the gateway closed would look like a credential problem on every
    request. That stops startup instead, and says which file.
    """
    path_setting = (
        f"{setting.removesuffix('_SECONDARY')}_PATH_SECONDARY"
        if setting.endswith("_SECONDARY")
        else f"{setting}_PATH"
    )
    if not path:
        return value
    if value:
        raise RuntimeError(f"Set {setting} or {path_setting}, not both.")
    try:
        pem = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise RuntimeError(
            f"{path_setting} names {path}, which could not be read: {error}"
        ) from error
    if not pem.strip():
        raise RuntimeError(f"{path_setting} names {path}, which is empty.")
    return pem


app = create_app(
    store=build_store(),
    cors_origins=get_settings().cors_allow_origins,
    rate_limiter=build_rate_limiter(),
    jwt_public_key=resolve_public_key(
        get_settings().jwt_public_key,
        get_settings().jwt_public_key_path,
        "SCHEDULER_JWT_PUBLIC_KEY",
    ),
    jwt_public_key_secondary=resolve_public_key(
        get_settings().jwt_public_key_secondary,
        get_settings().jwt_public_key_path_secondary,
        "SCHEDULER_JWT_PUBLIC_KEY_SECONDARY",
    ),
    api_docs=get_settings().api_docs,
)


def build_arg_parser(settings: Settings) -> argparse.ArgumentParser:
    """Command-line flags for `python -m scheduler.main`, defaulting to the settings."""
    parser = argparse.ArgumentParser(description="Public Intelligence Scheduler")
    parser.add_argument("--host", default=settings.host, help="interface to bind (SCHEDULER_HOST)")
    parser.add_argument(
        "--port", type=int, default=settings.port, help="port to listen on (SCHEDULER_PORT)"
    )
    return parser


def cli_main(argv: list[str] | None = None) -> None:
    """Serve the Scheduler. The entry point for `python -m scheduler.main`.

    The README named that command for months and it did nothing: with no `__main__`
    block the module imported the app and exited 0, and nothing read SCHEDULER_HOST
    or SCHEDULER_PORT. See specs/coordinator-first-run.md.
    """
    import uvicorn

    args = build_arg_parser(get_settings()).parse_args(argv)
    # The app object, not the "scheduler.main:app" import string: run as `-m`, this
    # module is `__main__`, and the string would import it a second time and open a
    # second store on the same database file.
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    cli_main()
