"""OpenAI-compatible REST API Gateway router."""

import asyncio
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import TYPE_CHECKING, Annotated, Any

if TYPE_CHECKING:
    from scheduler.registry.node_registry import NodeRegistry

import structlog
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from scheduler.api.auth import verify_auth_token
from scheduler.api.errors import GatewayError, stream_error_event
from scheduler.api.ingress import verify_jwt
from scheduler.api.nodes import get_mesh_client
from scheduler.core.config import Settings, get_settings
from scheduler.core.credit_ledger import CreditLedger
from scheduler.core.mesh_inference_client import MeshInferenceClient
from scheduler.core.metering import UsageMeter, UsageRecord
from scheduler.core.node_dispatch import (
    NodeDispatchError,
    infer_once,
    open_inference_stream,
)

# RUNTIME import, not TYPE_CHECKING. This module has no `from __future__ import
# annotations`, so every annotation is evaluated when the function is DEFINED --
# on Python 3.11 and 3.12. Python 3.14 defers them (PEP 649) and tolerates a
# TYPE_CHECKING-only name, which is why the local gate was green and all six
# 3.11/3.12 CI legs failed with `NameError: name 'Node' is not defined`.
#
# CLAUDE.md already warns that FastAPI resolves annotations at runtime; this is the
# same hazard reaching a plain helper. Pinned by
# tests/test_runtime_annotations_resolve.py, which catches it on any interpreter.
from scheduler.models.node import Node
from scheduler.models.openai import (
    ChatCompletionChunk,
    ChatCompletionChunkChoice,
    ChatCompletionChunkDelta,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseChoice,
    ChatMessage,
    CompletionUsage,
    ModelListResponse,
    ModelObject,
)

logger = structlog.stdlib.get_logger()

router = APIRouter(tags=["openai"])


async def verify_requester_or_fleet(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
    x_network_auth_token: Annotated[str | None, Header(alias="X-Network-Auth-Token")] = None,
) -> None:
    """Guard for the model catalogue: a requester's JWT, or the fleet token.

    `/v1/models` took only the fleet token, so a developer's OpenAI client could
    chat with its key and got 401 listing models with the same key. The developer
    holds a JWT and must not hold the fleet token, which admits nodes.

    A presented `Authorization` header is always judged by `verify_jwt` and is never
    skipped in favour of the other header: a bad bearer token is 401 even beside a
    good fleet token. Only a request with no `Authorization` at all is checked
    against the fleet token, which is what the website's server-side proxy sends.
    Both checks fail closed when unconfigured.
    """
    if authorization is not None:
        verify_jwt(request, authorization)
        return
    await verify_auth_token(x_network_auth_token, settings)


def messages_to_prompt(messages: list[ChatMessage]) -> str:
    """Convert OpenAI message list to a unified LLM prompt string."""
    parts: list[str] = []
    for msg in messages:
        role = msg.role
        content = msg.content
        if role == "system":
            parts.append(f"System: {content}")
        elif role == "user":
            parts.append(f"User: {content}")
        elif role == "assistant":
            parts.append(f"Assistant: {content}")
        else:
            parts.append(f"{role.capitalize()}: {content}")
    parts.append("Assistant:")
    return "\n\n".join(parts)


def estimate_tokens(text: str) -> int:
    """Estimate token count based on character length heuristic."""
    if not text:
        return 0
    return max(1, len(text) // 4)


@router.post(
    "/v1/chat/completions",
    response_model=None,
    summary="Create a chat completion (OpenAI API compatible)",
)
async def create_chat_completion(
    request: Request,
    req_data: ChatCompletionRequest,
    jwt_claims: Annotated[dict[str, Any], Depends(verify_jwt)],
    settings: Annotated[Settings, Depends(get_settings)],
    mesh_client: Annotated[MeshInferenceClient | None, Depends(get_mesh_client)],
) -> ChatCompletionResponse | StreamingResponse:
    """Create a chat completion for the provided prompt and parameters.

    `settings` is the dependency, not a `get_settings()` call: the route read the
    global for split inference and dispatch while its own dependencies read the
    injected one, so a request could see two settings objects (M-7763bcc197). The mesh
    client is a dependency for the same reason: built inside the route, it took its
    timeouts from the global.
    """
    tenant_id = jwt_claims.get("tenant_id")
    if not tenant_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid claims: Missing 'tenant_id' in token payload.",
        )

    # 1. Rate Limiting Guard
    rate_limiter = getattr(request.app.state, "rate_limiter", None)
    if rate_limiter is not None:
        allowed = await rate_limiter.acquire(tenant_id)
        if not allowed:
            logger.warning("openai_rate_limit_tripped", tenant_id=tenant_id)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Multi-tenant quota exhausted.",
            )

    # 2. Split inference is NOT IMPLEMENTED, and says so.
    #
    # This used to run the request through `LocalBoundaryEngine` -- seeded
    # `random.gauss` matrices over a toy vocabulary -- and return the result as a
    # normal 200 in the OpenAI response shape. Asking "What is the capital of
    # France?" with `x-split-inference: true` returned `content: 'token_556'`, which
    # every OpenAI-compatible client presents to a user as the model's answer.
    #
    # 501 is exactly the condition: the server understands the request and has no
    # implementation. A 400 would blame the caller for asking a reasonable question;
    # silently serving a non-split completion would tell them, in effect, that they
    # got what they asked for.
    #
    # The ~250-line execution block was DELETED rather than left behind this guard.
    # Dead code behind a disabled flag is how this happened: something written to be
    # finished later that stayed wired to the request path. Re-enabling split
    # inference now means writing it.
    # See specs/stop-returning-fabricated-completions.md.
    if (
        req_data.split_inference
        or request.headers.get("x-split-inference", "").lower() == "true"
        or getattr(settings, "enable_split_inference", False)
    ):
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=(
                "Split inference is not implemented. It is cut from v1 (see ROADMAP.md); "
                "the previous implementation returned simulated tokens. Retry without "
                "`split_inference` / `x-split-inference` for a single-node completion."
            ),
        )

    # 3. Select Target Node via Scheduling Engine or NodeRegistry
    registry: NodeRegistry = request.app.state.registry
    scheduling_engine = getattr(request.app.state, "scheduling_engine", None)

    task_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    target_node_id = None
    # Started before matchmaking, so the recorded duration is what the REQUESTER
    # waited, not just what the node spent generating. A host reading their
    # dashboard should see the cost of the whole round trip their machine was in.
    #
    # `perf_counter`, not `time`: this is an ELAPSED measurement, and the wall
    # clock is the wrong instrument for one. It is coarse (~15ms on Windows, so a
    # fast request measures exactly 0.0 and the host is credited nothing -- the
    # accrual is a product, so one zero factor zeroes it) and it is not monotonic
    # (an NTP correction mid-request can make the difference negative, which the
    # `max(0.0, ...)` below then floors to zero, silently). Only differences of
    # `perf_counter()` are meaningful, and only differences are taken. This is the
    # right clock for measuring an interval and the wrong one for timestamping an
    # event, which is why `recorded_at` still uses wall time.
    started_at = time.perf_counter()

    task_data = {
        "task_id": task_id,
        "requirements": {
            "model_name": req_data.model,
        },
    }

    # Whether the ENGINE assigned this request. When it did, the node is carrying
    # one count of in-flight pressure that must be released when the request
    # finishes -- success or failure -- or the next scheduling decision ranks a
    # busy node as if the work were still queued.
    engine_assigned = False
    released = False

    def _release() -> None:
        # Once per request, however it ends. Every exit path calls this, so it is
        # idempotent rather than each path tracking whether another already did.
        nonlocal released
        if engine_assigned and not released and scheduling_engine is not None:
            released = True
            scheduling_engine.release_assignment(str(target_node_id), tx_hash)

    if scheduling_engine is not None:
        try:
            tx_hash, target_node_id = await scheduling_engine.schedule_task(task_data)
            engine_assigned = True
        except ValueError as e:
            logger.warning("openai_scheduling_failed", error=str(e))
            await _refuse_if_model_is_unknown(registry, req_data.model)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"No suitable compute node available for model '{req_data.model}': {e}",
            ) from e
    else:
        # Fallback to direct registry scan
        all_nodes = await registry.list()
        for n in all_nodes:
            if req_data.model in n.available_models:
                target_node_id = n.node_id
                break
        if target_node_id is None:
            await _refuse_if_model_is_unknown(registry, req_data.model)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"No node available serving model '{req_data.model}'",
            )

    # Anything that ends this request before the stream is handed to Starlette --
    # the node leaving the registry, a cancelled dispatch, an unexpected error --
    # must still release the assignment (M-ead5abbb1a). Only NodeDispatchError did.
    try:
        target_node = await registry.get(target_node_id)
        if target_node is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Target node '{target_node_id}' is no longer registered.",
            )

        # The Raft proposal block that sat here is gone (ROADMAP C2). It proposed
        # through an engine whose only inbound path was an unauthenticated wildcard
        # Zenoh subscriber, and its failure branch swallowed every exception -- so a
        # broken consensus plane was invisible from here anyway.
        # 4. Dispatch to the node. Over the Zenoh mesh when it has been seen there -- the only
        # transport that reaches a node behind NAT, since `ip_address` is 127.0.0.1 for every
        # installer-provisioned node -- and by dialling its HTTP /infer otherwise. Transport
        # selection and credentials both live in scheduler/core/node_dispatch.py, shared with
        # schedule.py so the two proxy paths cannot drift apart.
        prompt_text = messages_to_prompt(req_data.messages)

        # Handle Non-Streaming (stream=False)
        if not req_data.stream:
            try:
                result = await infer_once(
                    registry=registry,
                    settings=settings,
                    mesh_client=mesh_client,
                    node_id=target_node_id,
                    ip_address=target_node.ip_address,
                    model=req_data.model,
                    prompt=prompt_text,
                    max_tokens=req_data.max_tokens,
                    temperature=req_data.temperature,
                    requester=tenant_id,
                )
            except NodeDispatchError as e:
                # Metered as a FAILURE rather than not metered at all. "Which node keeps
                # failing" is the question this table has to be able to answer, and it is
                # the cheapest input D1's canary work can build on. No credit accrues --
                # `_meter` only credits when `succeeded`.
                #
                # This was missed on the first pass: the record model documented
                # `succeeded=False` while the only path that could produce one raised
                # before reaching the meter, so the flag was unreachable. A mutation that
                # removed the `and succeeded` guard survived the test suite, which is how
                # it was found.
                _release()
                await _meter_shielded(
                    request,
                    request_id=task_id,
                    tenant_id=tenant_id,
                    node=target_node,
                    model=req_data.model,
                    prompt_tokens=estimate_tokens(prompt_text),
                    completion_tokens=0,
                    started_at=started_at,
                    succeeded=False,
                )
                raise HTTPException(status_code=e.status, detail=e.detail) from e

            _release()

            generated_text = result["response"]

            prompt_tokens = estimate_tokens(prompt_text)
            completion_tokens = estimate_tokens(generated_text)

            await _meter_shielded(
                request,
                request_id=task_id,
                tenant_id=tenant_id,
                node=target_node,
                model=req_data.model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                started_at=started_at,
            )

            return ChatCompletionResponse(
                id=task_id,
                object="chat.completion",
                created=int(time.time()),
                model=req_data.model,
                choices=[
                    ChatCompletionResponseChoice(
                        index=0,
                        message=ChatMessage(role="assistant", content=generated_text),
                        finish_reason="stop",
                    )
                ],
                usage=CompletionUsage(
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=prompt_tokens + completion_tokens,
                ),
            )

        # Handle Streaming (stream=True)
        #
        # The transport is chosen here rather than inside the generator, while nothing has been
        # sent to the requester yet. That is the only moment at which falling back from the mesh
        # to HTTP is still possible, and it lets the node's own error -- a model it has not
        # pulled, say -- come back as a real status code instead of an error chunk buried in a
        # 200 response.
        try:
            token_stream = await open_inference_stream(
                registry=registry,
                settings=settings,
                mesh_client=mesh_client,
                node_id=target_node_id,
                ip_address=target_node.ip_address,
                model=req_data.model,
                prompt=prompt_text,
                max_tokens=req_data.max_tokens,
                temperature=req_data.temperature,
            )
        except NodeDispatchError as e:
            _release()
            await _meter_shielded(
                request,
                request_id=task_id,
                tenant_id=tenant_id,
                node=target_node,
                model=req_data.model,
                prompt_tokens=estimate_tokens(prompt_text),
                completion_tokens=0,
                started_at=started_at,
                succeeded=False,
            )
            raise HTTPException(status_code=e.status, detail=e.detail) from e

        # Written by `sse_generator`, read by `metered_sse` after it finishes.
        #
        # `sse_generator` handles NodeDispatchError itself -- it emits an error chunk and
        # returns NORMALLY, because by then the response headers are long gone and there
        # is no status code left to set. That means the wrapper cannot tell success from
        # failure by watching for an exception: it sees a clean finish either way. This
        # dict is how the generator reports what really happened.
        #
        # Getting this wrong credited a node for a request that failed, which is the
        # precise incentive docs/decisions/D1-execution-integrity.md exists to avoid
        # creating. Pinned by
        # test_a_node_dying_mid_stream_is_recorded_as_a_FAILURE_and_credits_nobody.
        stream_outcome: dict[str, Any] = {"generated_chars": 0, "failed": False, "started": False}

        async def sse_generator() -> AsyncGenerator[str, None]:
            # 1) Send initial role chunk
            role_chunk = ChatCompletionChunk(
                id=task_id,
                object="chat.completion.chunk",
                created=int(time.time()),
                model=req_data.model,
                choices=[
                    ChatCompletionChunkChoice(
                        index=0,
                        delta=ChatCompletionChunkDelta(role="assistant", content=""),
                        finish_reason=None,
                    )
                ],
            )

            # 2) Relay tokens from whichever transport was chosen above. Both hand back plain
            # token strings, so no SSE or JSON unwrapping happens here any more -- that moved
            # into node_dispatch alongside the HTTP client that produces the framing.
            try:
                # Inside the try: a disconnect at this first yield must reach the
                # `finally` that closes the token stream (M-16d2227ec3).
                yield f"data: {role_chunk.model_dump_json()}\n\n"
                async for token_content in token_stream:
                    # The generated text, not the frame. The wrapper used to measure the
                    # length of the serialised `data: {...}` envelopes, which counts JSON
                    # punctuation, the model name and the request id once per token.
                    stream_outcome["generated_chars"] += len(token_content)
                    chunk_obj = ChatCompletionChunk(
                        id=task_id,
                        object="chat.completion.chunk",
                        created=int(time.time()),
                        model=req_data.model,
                        choices=[
                            ChatCompletionChunkChoice(
                                index=0,
                                delta=ChatCompletionChunkDelta(content=token_content),
                                finish_reason=None,
                            )
                        ],
                    )
                    yield f"data: {chunk_obj.model_dump_json()}\n\n"
            except NodeDispatchError as e:
                # Failed after the stream had opened. Too late for a status code, and too late
                # to switch transports, so the requester is told inside the stream.
                logger.error("openai_stream_node_error", error=e.detail, status=e.status)
                stream_outcome["failed"] = True
                # An `error` event, as OpenAI sends one, so a client raises. It used
                # to be `delta.content`, which a client renders as the model's words
                # (specs/in-stream-errors.md).
                yield stream_error_event(e.status, e.detail)
                # No [DONE]: a stream that ends the way a complete one does is
                # indistinguishable from a complete answer (roadmap N1).
                return
            except Exception as e:
                logger.error("openai_stream_error", error=str(e))
                stream_outcome["failed"] = True
                # The exception text goes to the log above, never to the requester:
                # it can hold paths, hosts or tokens (M-16f2614909).
                yield stream_error_event(500, "The stream failed with an internal error.")
                # No [DONE]: a stream that ends the way a complete one does is
                # indistinguishable from a complete answer (roadmap N1).
                return
            finally:
                # However this generator ends -- clean finish, node error, or the requester
                # disconnecting (GeneratorExit unwinds here) -- release the transport now.
                # Abandoning an async-for to GC finalization is lazy and unbounded; this is
                # what actually stops a mesh query's drain worker promptly.
                await token_stream.aclose()

            # 3) Final stop chunk
            stop_chunk = ChatCompletionChunk(
                id=task_id,
                object="chat.completion.chunk",
                created=int(time.time()),
                model=req_data.model,
                choices=[
                    ChatCompletionChunkChoice(
                        index=0,
                        delta=ChatCompletionChunkDelta(),
                        finish_reason="stop",
                    )
                ],
            )
            yield f"data: {stop_chunk.model_dump_json()}\n\n"
            yield "data: [DONE]\n\n"

        async def metered_sse() -> AsyncGenerator[str, None]:
            """Wrap the stream so usage is recorded however it ends.

            Streaming is the path where metering is easy to get wrong. The response has
            already started, so there is no return statement to hang the accounting on,
            and there are two different kinds of ending to tell apart:

            * **The generator raises.** A client that disconnects half way through does
              this. `finally` catches it, and the record says the request did not
              succeed -- the node spent real time either way.
            * **The generator returns cleanly having failed.** `sse_generator` handles
              `NodeDispatchError` itself, emits an error chunk and returns, because by
              then there is no status code left to set. From out here that is
              indistinguishable from success, which is why `stream_outcome` exists.
              Reading only the exception credited a node for a failed request.
            """
            stream_outcome["started"] = True
            inner = sse_generator()
            raised = False
            try:
                async for chunk in inner:
                    yield chunk
            except BaseException:
                # Includes GeneratorExit and CancelledError -- an abandoned connection
                # is the common case here, not an exceptional one.
                raised = True
                raise
            finally:
                try:
                    # Close the inner generator now: left to GC, its own `finally`
                    # (which closes the transport) ran whenever finalisation got to
                    # it (M-08138e8416).
                    await inner.aclose()
                finally:
                    # The assignment is over however the stream ended -- completed,
                    # node error, client disconnect. Release it here, where the meter
                    # already catches every kind of ending, so scheduling pressure
                    # tracks reality instead of waiting out its TTL.
                    _release()
                    await _record_stream(succeeded=not raised and not stream_outcome["failed"])

        async def _record_stream(*, succeeded: bool) -> None:
            await _meter_shielded(
                request,
                request_id=task_id,
                tenant_id=tenant_id,
                node=target_node,
                model=req_data.model,
                prompt_tokens=estimate_tokens(prompt_text),
                # Counted from the generated text the generator actually emitted,
                # not from the length of the SSE frames wrapping it.
                completion_tokens=(int(stream_outcome["generated_chars"]) // 4),
                started_at=started_at,
                succeeded=succeeded,
            )

        body = metered_sse()

        async def _on_response_closed() -> None:
            if stream_outcome["started"]:
                # Runs metered_sse's `finally` now if Starlette stopped iterating
                # at a `yield` (a failed send); a no-op if it already finished.
                await body.aclose()
                return
            # Never iterated -- the send of the response start failed, or the task
            # was cancelled first. An unstarted generator's `finally` never runs, so
            # nothing else would close the transport, release or meter
            # (M-e0c25b3250).
            try:
                await token_stream.aclose()
            finally:
                _release()
                await _record_stream(succeeded=False)

        return _ClosingStreamingResponse(
            body, on_close=_on_response_closed, media_type="text/event-stream"
        )
    except BaseException:
        _release()
        raise


async def _refuse_if_model_is_unknown(registry: Any, model: str) -> None:
    """Raise 404 `model_not_found` when nodes are registered and none lists `model`.

    Decision D16. Called only once matchmaking has found nobody. Returning means
    the caller's 503 stands: either no node is registered at all, which is an
    outage and not the requester's mistake, or a node does list the model and
    cannot take the request now. The set consulted is the one `/v1/models` lists.

    `registry` is typed loosely because `NodeRegistry` is a TYPE_CHECKING-only name
    here and a signature annotation has to resolve at runtime
    (tests/test_runtime_annotations_resolve.py).
    """
    nodes = await registry.list()
    if nodes and not any(model in node.available_models for node in nodes):
        raise GatewayError(
            status.HTTP_404_NOT_FOUND,
            f"The model '{model}' is not served by any node. GET /v1/models lists what is.",
            code="model_not_found",
            param="model",
        )


class _ClosingStreamingResponse(StreamingResponse):
    """A StreamingResponse that runs `on_close` however the ASGI call ends.

    Starlette neither starts nor closes the body iterator when the client is gone
    before or between sends, so cleanup that lives in the generator's `finally` is
    left to GC, or never runs at all if the generator never started.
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

    # ASGI scope/receive/send, typed loosely: starlette.types would make starlette
    # an undeclared direct dependency of this package.
    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._on_close()


# Metering tasks still running after the request that started them was cancelled.
# Held here because the event loop keeps only a weak reference to a task.
_pending_meters: set["asyncio.Task[None]"] = set()


async def _meter_shielded(request: Request, **kwargs: Any) -> None:
    """`_meter`, run so that cancelling the caller does not cancel the record.

    A disconnect cancels the streaming scope, and the `finally` that meters runs
    inside it: the first suspending write (the SQLite store's) was cancelled and the
    request went unrecorded (M-c35dff1de0, M-c40ed971f0). The caller may still see
    CancelledError; the record completes regardless.
    """
    task = asyncio.ensure_future(_meter(request, **kwargs))
    _pending_meters.add(task)
    task.add_done_callback(_pending_meters.discard)
    await asyncio.shield(task)


# Authenticated as of ROADMAP C10. These were public on a 2.6 judgement -- "a
# marketplace should let a developer see what is servable before obtaining a
# credential" -- and that premise no longer exists. D1 made this an invite-only
# trusted-host network and D8 made it a self-hosted control plane for hardware you
# already own, so there is no anonymous developer shopping around: anyone who should
# see the catalogue already holds a credential from the operator.
#
# What stays true is the other half of the 2.6 reasoning -- this discloses model
# NAMES only, never which node has what. That is why it was a close call then and is
# not one now: the benefit went away and the disclosure did not.
async def _meter(
    request: Request,
    *,
    request_id: str,
    tenant_id: str,
    node: Node,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    started_at: float,
    succeeded: bool = True,
) -> None:
    """Record what a request consumed, and credit the node that served it.

    ROADMAP 3.2 and 3.3 in one place, because splitting them would let the ledger
    and the usage table disagree about what happened. The ledger was defined and
    unit-tested since long before this and had **no caller in the running app** --
    hosts earned nothing, and `CreditLedger`'s own docstring said so.

    Deliberately non-fatal. A metering failure must not turn a completion the
    requester already received into an error: the tokens are theirs either way, and
    the honest failure mode for an accounting system is a gap in the record, not a
    lost response. The gap is logged at ERROR so it is visible rather than silent.

    **Credits are an accounting unit, not a currency**
    (docs/decisions/D2-economics.md). Nothing here is redeemable and there is no
    payout path -- that is a decision, not an unfinished feature.
    """
    meter: UsageMeter | None = getattr(request.app.state, "usage_meter", None)
    ledger: CreditLedger | None = getattr(request.app.state, "ledger", None)
    # `perf_counter`, matching how `started_at` was taken. See the comment there.
    duration = max(0.0, time.perf_counter() - started_at)

    # Two records, two tries: sharing one let a failed usage write skip the credit
    # for work that was done (M-0b66da0519). Each failure is its own logged gap.
    if meter is not None:
        try:
            await meter.record(
                UsageRecord(
                    request_id=request_id,
                    tenant_id=tenant_id,
                    node_id=node.node_id,
                    model=model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    duration_seconds=duration,
                    succeeded=succeeded,
                )
            )
        except Exception:
            logger.exception("metering_failed", request_id=request_id, node_id=node.node_id)
    # Only successful work accrues. Crediting a failed request would pay a node
    # for returning an error, which is precisely the incentive
    # docs/decisions/D1-execution-integrity.md exists to avoid creating.
    if ledger is not None and succeeded:
        try:
            # `ram_total_gb` is passed so a CPU-only host accrues at all. It is
            # ignored when the node has VRAM, so no GPU host is repriced by this.
            await ledger.record_host_contribution(
                node_id=node.node_id,
                vram_gb=node.gpu.vram_total_gb,
                duration_seconds=duration,
                ram_gb=node.ram_total_gb,
            )
        except Exception:
            logger.exception("crediting_failed", request_id=request_id, node_id=node.node_id)


@router.get(
    "/v1/models",
    response_model=ModelListResponse,
    summary="List available models",
    dependencies=[Depends(verify_requester_or_fleet)],
)
async def list_models(request: Request) -> ModelListResponse:
    """List all available models registered across active nodes."""
    registry: NodeRegistry = request.app.state.registry
    nodes = await registry.list()

    models_set: set[str] = set()
    for n in nodes:
        models_set.update(n.available_models)

    model_objects = [
        ModelObject(id=model_id, created=1700000000, owned_by="public-intelligence")
        for model_id in sorted(models_set)
    ]

    return ModelListResponse(object="list", data=model_objects)


@router.get(
    "/v1/models/{model_id}",
    response_model=ModelObject,
    summary="Retrieve model details",
    dependencies=[Depends(verify_requester_or_fleet)],
)
async def get_model(request: Request, model_id: str) -> ModelObject:
    """Retrieve details for a specific model ID."""
    registry: NodeRegistry = request.app.state.registry
    nodes = await registry.list()

    found = any(model_id in n.available_models for n in nodes)
    if not found:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Model '{model_id}' not found among active nodes.",
        )

    return ModelObject(id=model_id, created=1700000000, owned_by="public-intelligence")
