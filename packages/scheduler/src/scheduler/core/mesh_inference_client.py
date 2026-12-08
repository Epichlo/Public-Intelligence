"""Dispatches inference to a node over the Zenoh mesh.

A node behind residential NAT has no inbound port for the Scheduler to dial, and every
installer-provisioned node registers `ip_address = 127.0.0.1` regardless. It does hold an
outbound Zenoh session open, so this queries the node's inference queryable over that
session and reads the replies back. See `specs/node-reachability.md`.

Two failure modes matter and they are deliberately different exceptions:

- `MeshUnavailableError` -- nothing answered. The node may not have declared a queryable, the
  session may be down. The caller is free to fall back to HTTP. Only the absence of a reply
  means this: anything a peer *sends*, including a zenoh `reply_err`, is unauthenticated
  unless signed, and so cannot be allowed to choose the transport (decision D13).
- `MeshNodeError` -- the node answered, and the answer was a failure. Falling back would
  fail the same way while replacing a precise error (a 404 for an unpulled model) with a
  vague one, so the caller must surface it instead.

Zenoh's Python API is synchronous and delivers replies on its own threads, so replies are
drained on a worker thread and handed to the event loop through a queue. Draining the
blocking iterator, rather than passing a callback, is what makes "no queryable matched"
detectable immediately instead of only via the timeout: the iterator simply ends.
"""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import structlog

from scheduler.core.mesh_protocol import (
    build_request,
    infer_key_expr,
    verify_reply,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

logger = structlog.stdlib.get_logger()

DEFAULT_TIMEOUT_SECONDS = 120.0
DEFAULT_FIRST_REPLY_TIMEOUT_SECONDS = 5.0

# Sentinel pushed onto the bridge queue when the reply iterator is exhausted.
_END = object()

# Drain tasks are held here for their lifetime. Without a strong reference the loop may
# garbage-collect a pending task mid-query, which would silently truncate replies.
_drain_tasks: set[asyncio.Task[None]] = set()


# Mesh drains block a thread for as long as a stream is open, so they get their own
# pool. Sized for concurrent streams rather than CPU count: these threads wait on the
# network, they do not compute. Beyond this many, a new query waits for a free
# worker, misses its first-reply deadline, and falls back to HTTP -- which still has
# the default pool to itself.
_DRAIN_EXECUTOR = ThreadPoolExecutor(max_workers=64, thread_name_prefix="mesh-drain")


class MeshUnavailableError(Exception):
    """The node did not answer over the mesh. Falling back to HTTP is appropriate."""


class MeshNodeError(Exception):
    """The node answered with a failure. This must be surfaced, not retried elsewhere.

    Attributes:
        status: HTTP status the node reported.
    """

    def __init__(self, message: str, status: int = 500) -> None:
        super().__init__(message)
        self.status = status


def _failure_status(reply: dict[str, Any]) -> int:
    """The status a node's failure reply reports, if it is one a failure can have.

    Signed is not the same as well-formed: `int()` on the field raised ValueError or
    TypeError out of the client for a non-numeric one, and a "failure" claiming 200
    was passed on as a success status (M-a47d9bd439). Anything but an int in 400-599
    is the node misbehaving, which is a 502.
    """
    status = reply.get("status", 500)
    if isinstance(status, int) and not isinstance(status, bool) and 400 <= status <= 599:
        return status
    return 502


class _QueryBridge:
    """One query's reply queue, its drain worker, and the means to abandon both.

    Zenoh's Python API is synchronous: replies arrive on Zenoh's own threads, so
    `_start_query` parks a worker on a `to_thread` loop draining the blocking
    reply iterator into an asyncio queue. Without an owner able to STOP that
    drain, every first-reply timeout, abandoned stream or post-first-reply
    failure stranded one worker plus one growing queue until the full query
    timeout (120s) expired -- one leak per affected request.

    `abandon()` is the stop button. Closing the underlying iterator is what
    actually ends the worker -- the blocking `for` raises and the drain's
    `finally` runs -- because cancelling the wrapping task cannot interrupt a
    thread that is already inside `to_thread`. Idempotent, and safe to call
    whether or not the query ever produced anything.
    """

    def __init__(
        self,
        queue: asyncio.Queue[Any],
        task: asyncio.Task[None],
        replies: Any,
        cancel: Any = None,
    ) -> None:
        self.queue = queue
        self._task = task
        self._replies = replies
        self._cancel = cancel
        self._abandoned = False

    def abandon(self) -> None:
        """Stop draining: close the reply iterator and release the worker."""
        if self._abandoned:
            return
        self._abandoned = True

        # The query's CancellationToken ends the reply iterator at once, which is
        # what releases the worker thread (M-fd32561365).
        if self._cancel is not None:
            try:
                self._cancel.cancel()
            except Exception as e:
                logger.debug("mesh_query_cancel_failed", error=str(e))

        # Different zenoh versions expose different stop handles on the object
        # returned by `session.get`; try the known closers in order.
        for closer_name in ("close", "cancel"):
            closer = getattr(self._replies, closer_name, None)
            if callable(closer):
                try:
                    closer()
                except Exception as e:
                    # A refused close leaves the worker bounded by the query's
                    # own timeout instead of stranding it indefinitely.
                    logger.debug("mesh_query_close_failed", handle=closer_name, error=str(e))
                break

        self._task.cancel()


class MeshStream:
    """An open streaming reply whose first chunk has already arrived.

    The first chunk is consumed before this object is handed back so the caller's decision
    about falling back to HTTP happens while it is still safe to make -- once a chunk has
    been forwarded to the requester, switching transports is no longer possible.
    """

    def __init__(
        self,
        first_chunk: str | None,
        queue: asyncio.Queue[Any],
        node_id: str,
        *,
        bridge: _QueryBridge,
        finished: bool = False,
        first_index: int | None = None,
    ) -> None:
        self._first_chunk = first_chunk
        self._queue = queue
        self._bridge = bridge
        self._node_id = node_id
        self._last_index = 0 if first_index is None else first_index
        self._finished = finished
        # Every chunk is signed over its index (D13), so a repeated index can only be a
        # replay of a chunk already delivered -- refused, not appended twice.
        self._seen_indices: set[int] = set() if first_index is None else {first_index}

    async def aclose(self) -> None:
        """Abandon the stream: stop draining the underlying query.

        A caller that stops iterating early -- a disconnecting requester, a
        gateway bailing out -- must not leave the drain worker consuming the
        blocking reply iterator into a queue nobody reads until the query
        timeout. Idempotent; after this, iteration simply ends.
        """
        self._finished = True
        self._bridge.abandon()

    def __aiter__(self) -> AsyncIterator[str]:
        return self

    async def __anext__(self) -> str:
        if self._first_chunk is not None:
            chunk = self._first_chunk
            self._first_chunk = None
            return chunk

        if self._finished:
            raise StopAsyncIteration

        while True:
            item = await self._queue.get()

            if item is _END:
                # The node stopped replying without sending its terminator. Reporting this
                # as a clean end would hand back a truncated completion that the caller
                # could not distinguish from a complete one.
                self._finished = True
                raise MeshNodeError(
                    "Node stopped streaming without completing the response.", status=502
                )

            # Every ending abandons its own drain. Raising and leaving that to the
            # caller's aclose() kept the worker consuming the reply iterator for any
            # caller that did not (M-f380481fc5).
            if isinstance(item, BaseException):
                await self.aclose()
                raise MeshNodeError(f"Mesh stream failed: {item}", status=502) from item

            if not item.get("ok", False):
                await self.aclose()
                raise MeshNodeError(
                    str(item.get("error", "Node reported an error.")),
                    status=_failure_status(item),
                )

            if item.get("done"):
                await self.aclose()
                raise StopAsyncIteration

            index = item.get("i")
            if isinstance(index, int):
                if index in self._seen_indices:
                    await self.aclose()
                    raise MeshNodeError(
                        f"Node {self._node_id} sent stream chunk {index} twice.", status=502
                    )
                self._seen_indices.add(index)
                if index < self._last_index:
                    logger.warning(
                        "mesh_stream_out_of_order_chunk",
                        node_id=self._node_id,
                        index=index,
                        previous=self._last_index,
                    )
                self._last_index = index

            chunk = item.get("chunk")
            if chunk is None:
                continue
            return str(chunk)


class MeshInferenceClient:
    """Queries a node's inference queryable over an open Zenoh session."""

    def __init__(
        self,
        session: Any | None,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        first_reply_timeout: float = DEFAULT_FIRST_REPLY_TIMEOUT_SECONDS,
    ) -> None:
        """Initialize the client.

        Args:
            session: An open Zenoh session, or None if the Scheduler has no mesh.
            timeout: Total seconds a query may run. Must comfortably exceed generation
                time for the largest model a host serves.
            first_reply_timeout: Seconds to wait for the *first* reply before giving up
                and letting the caller fall back. Deliberately much shorter than
                `timeout`: it bounds what an unreachable node costs per request.
        """
        self._session = session
        self._timeout = timeout
        self._first_reply_timeout = first_reply_timeout

    async def infer(
        self,
        *,
        node_id: str,
        token: str,
        model: str,
        prompt: str,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> dict[str, str]:
        """Run one non-streaming inference on a node.

        Returns:
            The node's `{"model": ..., "response": ...}`.

        Raises:
            MeshUnavailableError: The node did not answer.
            MeshNodeError: The node answered with a failure.
        """
        bridge = self._start_query(
            node_id=node_id,
            token=token,
            model=model,
            prompt=prompt,
            stream=False,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        reply = await self._first_reply(bridge, node_id)

        if not reply.get("ok", False):
            # The node answered with a failure; whatever else it sends is nobody's
            # business now. Abandon before raising so the worker does not drain on.
            bridge.abandon()
            raise MeshNodeError(
                str(reply.get("error", "Node reported an error.")),
                status=_failure_status(reply),
            )

        # The one reply a non-streaming query needs has arrived. Abandon now rather
        # than leave the drain running until Zenoh ends the iterator (M-2fc5114bc2).
        bridge.abandon()
        return {
            "model": str(reply.get("model", model)),
            "response": str(reply.get("response", "")),
        }

    async def open_stream(
        self,
        *,
        node_id: str,
        token: str,
        model: str,
        prompt: str,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> MeshStream:
        """Start a streaming inference and wait for its first chunk.

        Returns:
            A `MeshStream` that yields the first chunk and everything after it.

        Raises:
            MeshUnavailableError: The node did not answer. Nothing has been sent to the
                requester yet, so the caller may still fall back to HTTP.
            MeshNodeError: The node answered with a failure.
        """
        bridge = self._start_query(
            node_id=node_id,
            token=token,
            model=model,
            prompt=prompt,
            stream=True,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        reply = await self._first_reply(bridge, node_id)

        if not reply.get("ok", False):
            bridge.abandon()
            raise MeshNodeError(
                str(reply.get("error", "Node reported an error.")),
                status=_failure_status(reply),
            )

        if reply.get("done"):
            # A complete but empty generation -- a valid answer, so it must not look like
            # an unreachable node. Represent it as a stream that yields nothing.
            return MeshStream(None, bridge.queue, node_id, bridge=bridge, finished=True)

        chunk = reply.get("chunk")
        if chunk is None:
            bridge.abandon()
            raise MeshNodeError("Node sent a reply with no content.", status=502)

        index = reply.get("i")
        return MeshStream(
            str(chunk),
            bridge.queue,
            node_id,
            bridge=bridge,
            first_index=index if isinstance(index, int) else None,
        )

    def _start_query(
        self,
        *,
        node_id: str,
        token: str,
        model: str,
        prompt: str,
        stream: bool,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> _QueryBridge:
        """Send the query and start draining replies into an asyncio queue.

        Returns:
            A bridge owning the reply queue and drain worker. Callers that give
            up on the query -- timeout, error, abandoned stream -- MUST call
            `bridge.abandon()`, or one worker thread plus one queue leaks per
            request until the query timeout.

        Raises:
            MeshUnavailableError: If there is no session, or Zenoh refused the query.
        """
        if self._session is None:
            raise MeshUnavailableError("Scheduler has no Zenoh session.")

        import zenoh

        envelope = build_request(
            node_id=node_id,
            model=model,
            prompt=prompt,
            stream=stream,
            token=token,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        payload = json.dumps(envelope).encode("utf-8")
        # Every reply must be signed over this nonce with this node's token (D13).
        nonce: str = envelope["nonce"]

        # What actually stops the query: zenoh 1.x's reply handler has no `close` or
        # `cancel`, so `abandon()` closing it did nothing and an abandoned stream
        # kept its worker draining until the node finished (M-fd32561365).
        cancel = zenoh.CancellationToken()
        try:
            replies = self._session.get(
                infer_key_expr(node_id),
                payload=payload,
                timeout=self._timeout,
                # Required, not a preference: every streamed chunk replies on the same key
                # expression, and the default AUTO consolidation may drop samples sharing
                # a key -- which would silently discard tokens.
                consolidation=zenoh.ConsolidationMode.NONE,
                cancellation_token=cancel,
            )
        except Exception as e:
            raise MeshUnavailableError(f"Mesh query could not be sent: {e}") from e

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Any] = asyncio.Queue()

        def drain() -> None:
            """Consume the blocking reply iterator on a worker thread."""
            try:
                for reply in replies:
                    error = getattr(reply, "err", None)
                    if error is not None:
                        # A zenoh-level `reply_err`. Our node never sends one, and nothing
                        # signs it, so any mesh peer can. It used to mean "unavailable,
                        # fall back to HTTP" -- which let that peer pick the transport.
                        # Unauthenticated, so treated like any unsigned reply: a node
                        # failure, never a fallback (decision D13).
                        logger.warning("mesh_reply_err_rejected", node_id=node_id)
                        loop.call_soon_threadsafe(
                            queue.put_nowait,
                            MeshNodeError(
                                f"Node {node_id} sent an unauthenticated mesh error reply.",
                                status=502,
                            ),
                        )
                        continue

                    sample = getattr(reply, "ok", None)
                    if sample is None:
                        continue

                    try:
                        raw = sample.payload.to_bytes()
                    except AttributeError:
                        raw = bytes(sample.payload)

                    try:
                        decoded = verify_reply(raw, node_id=node_id, nonce=nonce, token=token)
                    except Exception as e:
                        # A node failure, never data, and not a reason to fall back: a
                        # peer forging replies must not be able to steer traffic either
                        # (decision D13). Any exception, not only MeshReplyError: one
                        # that escaped here reached the catch-all below as "unavailable"
                        # and fell back to HTTP. A present reply is never silence.
                        logger.warning("mesh_reply_rejected", node_id=node_id, reason=str(e))
                        loop.call_soon_threadsafe(
                            queue.put_nowait,
                            MeshNodeError(
                                f"Node {node_id} sent an unsigned or invalid mesh reply: {e}",
                                status=502,
                            ),
                        )
                        continue

                    loop.call_soon_threadsafe(queue.put_nowait, decoded)
            except Exception as e:
                # Includes the GeneratorExit-style failure `abandon()` induces by
                # closing the iterator: the drain stops cleanly either way.
                loop.call_soon_threadsafe(queue.put_nowait, MeshUnavailableError(str(e)))
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, _END)

        # The caller waits on the queue, never on this task, so it needs an owner for its
        # whole life -- see `_drain_tasks`.
        # A dedicated pool, NOT asyncio's default executor. A drain parks its worker
        # for the whole life of a stream, and the default pool also runs getaddrinfo:
        # enough open streams stalled DNS for every HTTP dispatch, including the HTTP
        # fallback a failing mesh depends on (audit finding M-ac2102ed05).
        async def _drain_in_pool() -> None:
            await loop.run_in_executor(_DRAIN_EXECUTOR, drain)

        task = asyncio.ensure_future(_drain_in_pool())
        _drain_tasks.add(task)
        task.add_done_callback(_drain_tasks.discard)
        return _QueryBridge(queue, task, replies, cancel)

    async def _first_reply(self, bridge: _QueryBridge, node_id: str) -> dict[str, Any]:
        """Await the first reply, or declare the node unreachable over the mesh."""
        try:
            item = await asyncio.wait_for(bridge.queue.get(), timeout=self._first_reply_timeout)
        except TimeoutError as e:
            # Nothing arrived. Abandoning is what keeps this cheap: without it the
            # drain worker kept consuming the blocking iterator into an orphaned
            # queue until the full query timeout.
            bridge.abandon()
            raise MeshUnavailableError(
                f"Node {node_id} did not answer over the mesh within {self._first_reply_timeout}s."
            ) from e
        except BaseException:
            # A cancelled caller -- the requester disconnected -- gives up on the
            # query just as surely as a timeout does (M-cbe0a8412c).
            bridge.abandon()
            raise

        if item is _END:
            raise MeshUnavailableError(f"No queryable answered for node {node_id}.")

        if isinstance(item, MeshNodeError):
            # An unsigned or forged reply (D13): a node failure, abandoned like any other.
            bridge.abandon()
            raise item

        if isinstance(item, MeshUnavailableError):
            # The drain failing is followed by more draining, not by the end of the
            # iterator, so it must abandon like a timeout (M-2588951942).
            bridge.abandon()
            raise item

        if isinstance(item, BaseException):
            raise MeshUnavailableError(str(item)) from item

        result: dict[str, Any] = item
        return result
