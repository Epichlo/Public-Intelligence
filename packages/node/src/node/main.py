"""Main entrypoint for the Public Intelligence Node."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from node.api import control_router, router
from node.core.completion_cache import CompletionCache
from node.core.configuration import get_settings
from node.core.logging import setup_logging
from node.runtime import Runtime

settings = get_settings()
setup_logging(settings.log_level)


async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's 422 shape, minus the client's own values.

    The default handler echoes each offending value as `detail[].input`. A
    non-finite number there (`NaN`, `Infinity`, `1e999`, all accepted by Python's
    JSON parser) cannot be encoded, so a bad request became a 500
    (tests/test_non_finite_numbers_are_a_422.py). `ctx` can hold the raised
    exception object, so it goes too: each error is its `type`, `loc` and `msg`.
    """
    detail = [
        {
            "type": str(error.get("type", "")),
            "loc": [
                part if isinstance(part, str | int) else str(part) for part in error.get("loc", ())
            ],
            "msg": str(error.get("msg", "")),
        }
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Lifespan manager for the FastAPI application.

    Handles startup and shutdown events for the application.
    """
    # One memo instance, shared by the API route and the Runtime: the route
    # serves from it, the model-refresh loop invalidates into it when a tag's
    # digest changes. Built here rather than lazily in the dependency so both
    # halves provably hold the same object.
    completion_cache = CompletionCache(
        ttl_seconds=settings.completion_cache_ttl_seconds,
        max_bytes=settings.completion_cache_max_bytes,
    )
    app.state.completion_cache = completion_cache
    runtime = Runtime(settings, completion_cache=completion_cache)
    app.state.runtime = runtime
    app.state.ollama_client = runtime.ollama_client
    app.state.scheduler_client = runtime.scheduler_client

    await runtime.start()
    yield
    await runtime.stop()


def create_app(cors_origins: list[str] | None = None) -> FastAPI:
    """Build the Node's FastAPI application.

    Args:
        cors_origins: Browser origins allowed to read this Node's responses
            cross-origin. `None` or empty installs no CORS middleware at all.
            Injected rather than read from settings here, so a value in a host's
            `.env` cannot change what the test suite exercises.

    Extracted from module scope by ROADMAP 2.3. What was here before was
    `allow_origins=["*"]` with `allow_credentials=True`, which does NOT send a
    wildcard -- Starlette reflects the caller's own Origin back and sets
    allow-credentials. A Node runs on a host's own machine, usually on localhost,
    so that made it readable from any page that host visited in a browser.
    See specs/close-the-open-http-surface.md.
    """
    application = FastAPI(
        title="Public Intelligence Node",
        description="Compute worker for the Public Intelligence network.",
        version="1.1.0",
        lifespan=lifespan,
    )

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

    # Not installed at all when there are no origins -- see the Scheduler's
    # create_app for why that is different from installing it with an empty list.
    if cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Network-Auth-Token"],
        )

    application.add_exception_handler(RequestValidationError, _validation_error)  # type: ignore[arg-type]
    application.include_router(router)
    application.include_router(control_router)
    return application


app = create_app(cors_origins=settings.cors_allow_origins)


def cli_main() -> None:
    """CLI entrypoint for running the Public Intelligence Node."""
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(description="Public Intelligence Node runner")
    parser.add_argument("--host", type=str, default=settings.host, help="Host interface to bind")
    parser.add_argument("--port", type=int, default=settings.port, help="Port to listen on")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload")
    args = parser.parse_args()

    uvicorn.run(
        "node.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    cli_main()
