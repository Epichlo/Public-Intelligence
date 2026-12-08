"""Inference API routes."""

import json
import logging
import re
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse

from node.api.auth import verify_node_auth
from node.clients import OllamaClient, OllamaError
from node.core.completion_cache import CompletionCache
from node.models import InferenceRequest, InferenceResponse, ModelInfo

logger = logging.getLogger(__name__)

router = APIRouter()


def _sse_error_frame(status_code: int, message: str) -> str:
    """Build one terminal SSE frame reporting a stream that ended early.

    Shaped like the mesh protocol's encode_error payload ({"ok", "status",
    "error"}): no chunk Ollama emits ever carries an "ok" key, so a parser
    can distinguish this frame from every legitimate end-of-stream.
    """
    return f"data: {json.dumps({'ok': False, 'status': status_code, 'error': message})}\n\n"


class _ClosingStreamingResponse(StreamingResponse):
    """A StreamingResponse that runs `on_close` however the ASGI call ends.

    Starlette neither starts nor closes the body iterator when the client is gone
    before the first send, so a stream opened before answering would be left to GC.
    The Scheduler's gateway carries the same small class; the node may not import it.
    """

    def __init__(
        self,
        content: AsyncGenerator[str, None],
        *,
        on_close: Callable[[], Awaitable[None]],
        media_type: str,
    ) -> None:
        super().__init__(content, media_type=media_type)
        self._on_close = on_close

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._on_close()


def get_ollama_client(request: Request) -> OllamaClient:
    """Dependency injection function to retrieve the OllamaClient instance."""
    client = getattr(request.app.state, "ollama_client", None)
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="OllamaClient is not initialized in application state.",
        )
    return cast("OllamaClient", client)


def get_completion_cache(request: Request) -> CompletionCache:
    """Dependency injection function to retrieve the global CompletionCache instance."""
    cache = getattr(request.app.state, "completion_cache", None)
    if cache is None:
        cache = CompletionCache()
        request.app.state.completion_cache = cache
    return cache


# Protected per route rather than router-wide: /health and /health/ready below
# must stay reachable without credentials for container HEALTHCHECK and liveness
# probes. /infer spends the host's GPU, so it is not left open.
@router.post(
    "/infer",
    response_model=InferenceResponse,
    summary="Execute inference against a local model",
    dependencies=[Depends(verify_node_auth)],
)
async def infer(
    request: InferenceRequest,
    ollama_client: Annotated[OllamaClient, Depends(get_ollama_client)],
    completion_cache: Annotated[CompletionCache, Depends(get_completion_cache)],
) -> InferenceResponse | StreamingResponse:
    """Delegate inference to the Ollama client, memoizing whole completions."""
    # Streaming responses are never replayed from the memo: a cached hit would
    # collapse the token stream into one chunk and change the shape callers
    # see. Streamed requests therefore always run against Ollama with the full
    # prompt. (A character-level prefix split used to sit here and rewrite
    # `request.prompt` down to the unmatched tail -- sending an EMPTY prompt on
    # an exact repeat. See node/core/completion_cache.py.)
    if request.stream:
        generator = ollama_client.generate_stream(request)
        # An async generator runs nothing until it is first iterated, so calling
        # generate_stream raised nothing and the 404 mapping below never ran: a missing
        # model came back as 200 plus an in-band 502 frame (M-cc161b8fcb). Take the
        # first chunk BEFORE answering, while an HTTP status is still possible.
        first: str | None
        try:
            first = await anext(generator)
        except StopAsyncIteration:
            first = None
        except OllamaError as e:
            await generator.aclose()
            if "not found" in str(e).lower():
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=str(e),
                ) from e
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(e),
            ) from e

        async def stream_wrapper() -> AsyncGenerator[str, None]:
            # This used to build a `BackpressuredStreamRouter` whenever the node
            # had a live Zenoh session, and republish every generated chunk to
            # `public-intelligence/net/transport/stream/{id}`. Two defects, both
            # live, neither caught by any test because no test ever handed this
            # route a session that was not a mock:
            #
            # 1. PLAINTEXT LEAK. Completion text went onto the shared mesh in the
            #    clear, on a key any peer can subscribe to with a `**` wildcard,
            #    with no subscriber anywhere in this codebase. ROADMAP 2.7 spent
            #    a whole protocol change AES-256-GCM enveloping *telemetry* on
            #    that same mesh; the actual generated text was travelling beside
            #    it unprotected. The route also yielded `session_id: <id>` as the
            #    first line of the SSE body -- not a valid SSE field, and it
            #    handed the caller the topic to subscribe to.
            #
            # 2. DEADLOCK. `send_chunk` blocks once `sent - acked >= window_size`
            #    (default 4) and nothing in this repository ever sends an ACK, so
            #    any response longer than four chunks hung forever. Streaming was
            #    broken on precisely the deployment this project is built for: a
            #    node attached to the mesh.
            #
            # It was split-inference plumbing. Split inference is cut from v1 and
            # the gateway answers 501 for it (ROADMAP N1), so this served a
            # feature the product does not have. Removed rather than guarded --
            # dead code behind a disabled flag is how N1 happened.
            #
            # Pinned by tests/test_streaming_does_not_publish_to_the_mesh.py.
            #
            # A failure after the headers are sent cannot become an HTTP
            # error status -- the status line is already on the wire. With no
            # framing, uvicorn just closes the body and a truncated completion
            # is indistinguishable from a finished one: Ollama dying mid-answer
            # read as a normal end of stream. One explicit terminal frame makes
            # that machine-detectable.
            try:
                if first is not None:
                    yield first
                async for chunk in generator:
                    yield chunk
            except OllamaError as e:
                yield _sse_error_frame(502, str(e))
            except Exception as e:
                # Logged as well as framed: the frame reaches the caller only,
                # and the operator had no trace of it (M-fd97f9c8e7).
                logger.exception("Inference stream failed mid-answer: %s", e)
                yield _sse_error_frame(500, f"stream failed: {e}")

        # Ollama's stream is open now, so it is closed however the response ends,
        # including one that is never sent (M-89da34fc5e).
        return _ClosingStreamingResponse(
            stream_wrapper(), on_close=generator.aclose, media_type="text/event-stream"
        )

    # An exact repeat of a prompt this node has already answered with THIS
    # model is served verbatim from the memo, without spending the host's GPU
    # on it again. The model is part of the key: identical prompts to two
    # models are different questions.
    #
    # A request with temperature > 0 asks for a fresh sample every time, so it is
    # neither served from the memo nor stored in it: a stored sample would quietly
    # make it deterministic (specs/temperature-reaches-ollama.md). Temperature 0 and
    # an absent temperature are memoised, under separate keys.
    #
    # And only for a request that says whose it is (D22). Every relayed request
    # carries this node's one token, so without `cache_scope` tenant B was served
    # tenant A's stored answer -- showing, by content and by speed, that A asked it.
    # No scope, no memo: fail closed.
    memoisable = request.cache_scope is not None and (
        request.temperature is None or request.temperature == 0
    )
    generation = completion_cache.generation(request.model)
    if memoisable:
        cached = completion_cache.lookup(
            request.model,
            request.prompt,
            request.max_tokens,
            request.temperature,
            scope=request.cache_scope,
        )
        if cached is not None:
            return InferenceResponse(model=request.model, response=cached)

    try:
        response = await ollama_client.generate(request)
    except OllamaError as e:
        if "not found" in str(e).lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(e),
            ) from e
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        ) from e

    if memoisable:
        completion_cache.insert(
            request.model,
            request.prompt,
            response.response,
            generation,
            max_tokens=request.max_tokens,
            temperature=request.temperature,
            scope=request.cache_scope,
        )
    return response


@router.get(
    "/models",
    response_model=list[ModelInfo],
    summary="List all hosted models",
    dependencies=[Depends(verify_node_auth)],
)
async def list_models(
    ollama_client: Annotated[OllamaClient, Depends(get_ollama_client)],
) -> list[ModelInfo]:
    """Delegate model listing directly to the Ollama client."""
    try:
        return await ollama_client.list_models()
    except OllamaError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        ) from e


@router.get(
    "/health",
    summary="Get Node and Ollama health status",
)
async def health(
    ollama_client: Annotated[OllamaClient, Depends(get_ollama_client)],
) -> dict[str, Any]:
    """Check both the Node liveness and the local Ollama server connectivity."""
    is_ollama_healthy = await ollama_client.health()
    if is_ollama_healthy:
        return {"status": "healthy", "ollama": True}
    return {"status": "degraded", "ollama": False}


_SCHEDULER_STATUS = re.compile(r"failed with status (\d{3})")


def _public_heartbeat_error(error: str | None) -> str | None:
    """The KIND of heartbeat failure, never its text.

    /health/ready is unauthenticated. The raw error carried the Scheduler's response
    body and, for a failed connection, its URL -- readable by anyone who could reach
    this port (audit finding M-84cbfb38db). The full text stays in the node's log.
    """
    if error is None:
        return None
    status_match = _SCHEDULER_STATUS.search(error)
    return f"Scheduler HTTP {status_match.group(1)}" if status_match else "Scheduler unreachable"


_REGISTRATION_HINTS = {
    "401": (
        "The Scheduler did not accept the fleet token. Set NODE_FLEET_TOKEN in "
        "packages/node/.env to the operator's SCHEDULER_NETWORK_AUTH_TOKEN and restart."
    ),
    "403": (
        "The Scheduler refused admission. It probably requires an invite code: ask the "
        "operator for one and set NODE_INVITE_CODE in packages/node/.env."
    ),
    "422": (
        "The Scheduler rejected what this node reported about itself. Check NODE_ID is a "
        "plain name (letters, digits, '.', '_', '-') and see the node's log."
    ),
}


def registration_problem(error: str | None) -> dict[str, str] | None:
    """Why registration is outstanding, as a kind and a next step.

    Built from the KIND of failure only. /health/ready is unauthenticated, so the
    Scheduler's reply text and its address never leave through here, for the same
    reason `_public_heartbeat_error` strips them.
    """
    kind = _public_heartbeat_error(error)
    if kind is None:
        return None
    status_match = _SCHEDULER_STATUS.search(error or "")
    if status_match is None:
        hint = (
            "Nothing answered at the Scheduler's address. Check NODE_SCHEDULER_URL in "
            "packages/node/.env and that the Scheduler is running. The node keeps retrying."
        )
    else:
        hint = _REGISTRATION_HINTS.get(
            status_match.group(1),
            "The Scheduler answered with an error. See the Scheduler's log; "
            "the node keeps retrying.",
        )
    return {"kind": kind, "hint": hint}


@router.get(
    "/health/ready",
    summary="Get Node readiness and network state",
)
async def readiness(
    fastapi_request: Request,
    response: Response,
    ollama_client: Annotated[OllamaClient, Depends(get_ollama_client)],
) -> dict[str, Any]:
    """Expose the runtime dependencies required to execute inference."""
    runtime = getattr(fastapi_request.app.state, "runtime", None)
    ollama_ready = await ollama_client.health()
    runtime_ready = runtime is not None and runtime.is_running
    scheduler_registered = (
        runtime is not None
        and runtime.is_running
        and getattr(runtime, "registration_status", None) == "registered"
    )
    wan_connected = (
        runtime is not None
        and runtime.is_running
        and getattr(runtime, "zenoh_client", None) is not None
        and runtime.zenoh_client.is_connected()
    )
    # The evidence wan_connected is judged from, exposed so a "degraded" answer
    # can be checked against it: how long since a heartbeat actually left.
    zenoh_client = getattr(runtime, "zenoh_client", None) if runtime is not None else None
    seconds_since_publish = getattr(zenoh_client, "seconds_since_last_publish", None)
    wan_last_publish_age_seconds = (
        seconds_since_publish() if callable(seconds_since_publish) else None
    )
    inference_ready = runtime_ready and ollama_ready and scheduler_registered
    last_error = getattr(runtime, "last_registration_error", None)
    problem = (
        registration_problem(last_error)
        if not scheduler_registered and isinstance(last_error, str)
        else None
    )
    is_ready = inference_ready
    response.status_code = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ready" if is_ready else "degraded",
        "runtime": runtime_ready,
        "ollama": ollama_ready,
        "scheduler_registered": scheduler_registered,
        # Why not, when it is not: the kind of failure and what to change. Null once
        # registered, and null while the first attempt is still in flight.
        "registration_error": problem["kind"] if problem else None,
        "registration_hint": problem["hint"] if problem else None,
        "wan_connected": wan_connected,
        "wan_last_publish_age_seconds": wan_last_publish_age_seconds,
        "inference_ready": inference_ready,
        "last_heartbeat_at": (runtime.last_heartbeat_at if runtime is not None else None),
        "last_heartbeat_ok": (runtime.last_heartbeat_ok if runtime is not None else False),
        "last_heartbeat_error": _public_heartbeat_error(
            runtime.last_heartbeat_error if runtime is not None else None
        ),
    }
