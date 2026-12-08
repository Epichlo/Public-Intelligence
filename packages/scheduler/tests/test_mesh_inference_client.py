"""Tests for the Scheduler's mesh inference client.

The distinction this module exists to get right is between *the node did not answer* and
*the node answered with a failure*. The first must fall back to HTTP; the second must not,
because retrying over another transport would just fail the same way while hiding the real
error from the caller. So the two are separate exception types, asserted separately below.

The Zenoh session is faked here. The real router is exercised in the root suite
(`tests/test_mesh_inference_e2e.py`).
"""

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, NoReturn
from unittest.mock import MagicMock

import pytest

from scheduler.core import mesh_inference_client as mic
from scheduler.core.mesh_inference_client import (
    MeshInferenceClient,
    MeshNodeError,
    MeshUnavailableError,
)
from scheduler.core.mesh_protocol import (
    encode_chunk,
    encode_done,
    encode_error,
    encode_result,
    infer_key_expr,
    verify_request,
)

NODE_ID = "node-mesh-client"
TOKEN = "client-side-secret"


class FakePayload:
    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    def to_bytes(self) -> bytes:
        return self._raw


class FakeSample:
    def __init__(self, raw: bytes) -> None:
        self.payload = FakePayload(raw)


class FakeReply:
    """A successful zenoh reply.

    `raw` may be a function of the query's nonce: since decision D13 a node signs every
    reply over the request's nonce, which only exists once the client has sent it.
    Sessions call `bind` with that nonce before yielding the reply.
    """

    def __init__(self, raw: bytes | Callable[[str], bytes]) -> None:
        self._make = raw if callable(raw) else None
        self.ok = None if callable(raw) else FakeSample(raw)
        self.err = None

    def bind(self, nonce: str) -> "FakeReply":
        if self._make is not None:
            self.ok = FakeSample(self._make(nonce))
        return self


def signed(encoder: Callable[..., bytes], *args: Any, **kwargs: Any) -> Callable[[str], bytes]:
    """A reply as NODE_ID signs it for whichever request it answers (D13)."""
    return lambda nonce: encoder(*args, **kwargs, node_id=NODE_ID, nonce=nonce, token=TOKEN)


def _bind(replies: list[Any], kwargs: dict[str, Any]) -> list[Any]:
    """Sign each lazily-built reply for the query the client just sent."""
    nonce = json.loads(kwargs["payload"])["nonce"]
    return [r.bind(nonce) if isinstance(r, FakeReply) else r for r in replies]


class FakeReplyError:
    """A zenoh-level error reply, as `Query.reply_err` produces."""

    def __init__(self, message: str = "queryable exploded") -> None:
        self.ok = None
        self.err = FakePayload(message.encode())


class FakeSession:
    """Returns a fixed reply sequence and records the query it was asked to send."""

    def __init__(self, replies: list[Any] | None = None, raises: Exception | None = None) -> None:
        self._replies = replies if replies is not None else []
        self._raises = raises
        self.calls: list[dict[str, Any]] = []

    def get(self, selector: str, *args: Any, **kwargs: Any) -> Iterator[object]:
        self.calls.append({"selector": selector, **kwargs})
        if self._raises is not None:
            raise self._raises
        return iter(_bind(self._replies, kwargs))


class SlowSession:
    """Never produces a reply, so the first-reply deadline is what ends the wait."""

    def __init__(self, delay: float = 30.0) -> None:
        self.delay = delay
        self.calls: list[dict[str, Any]] = []

    def get(self, selector: str, *args: Any, **kwargs: Any) -> Iterator[object]:
        self.calls.append({"selector": selector, **kwargs})

        def generator() -> Iterator[object]:
            time.sleep(self.delay)
            return
            yield

        return generator()


def _client(session: Any, **kwargs: Any) -> MeshInferenceClient:
    kwargs.setdefault("first_reply_timeout", 0.3)
    return MeshInferenceClient(session, **kwargs)


@pytest.mark.asyncio
async def test_non_streaming_request_returns_the_completion() -> None:
    session = FakeSession([FakeReply(signed(encode_result, "llama3", "the answer"))])
    client = _client(session)

    result = await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")

    assert result == {"model": "llama3", "response": "the answer"}


@pytest.mark.asyncio
async def test_query_goes_to_that_node_and_is_signed_for_it() -> None:
    """The node verifies the signature, so a malformed query would simply be refused."""
    session = FakeSession([FakeReply(signed(encode_result, "llama3", "ok"))])
    client = _client(session)

    await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="the prompt")

    call = session.calls[0]
    assert call["selector"] == infer_key_expr(NODE_ID)
    verified = verify_request(call["payload"], node_id=NODE_ID, token=TOKEN)
    assert verified.model == "llama3"
    assert verified.prompt == "the prompt"
    assert verified.stream is False


@pytest.mark.asyncio
async def test_streaming_query_is_signed_as_streaming() -> None:
    """`stream` is inside the signed digest, so it cannot be flipped in transit."""
    session = FakeSession([FakeReply(signed(encode_chunk, 0, "a")), FakeReply(signed(encode_done))])
    client = _client(session)

    stream = await client.open_stream(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p")
    async for _ in stream:
        pass

    verified = verify_request(session.calls[0]["payload"], node_id=NODE_ID, token=TOKEN)
    assert verified.stream is True


@pytest.mark.asyncio
async def test_replies_are_not_consolidated() -> None:
    """Streaming chunks all share one key expression.

    Under the default AUTO consolidation Zenoh may drop samples with the same key, which
    would silently eat tokens. NONE is required, not a preference.
    """
    session = FakeSession([FakeReply(signed(encode_result, "llama3", "ok"))])
    client = _client(session)

    await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")

    import zenoh

    consolidation = session.calls[0].get("consolidation")
    assert consolidation is not None, "query did not set a consolidation mode"
    assert consolidation == zenoh.ConsolidationMode.NONE, (
        f"consolidation was {consolidation}; anything but NONE may drop streamed chunks"
    )


@pytest.mark.asyncio
async def test_no_reply_is_mesh_unavailable() -> None:
    """Nothing answered, so the caller is free to try HTTP."""
    session = FakeSession([])
    client = _client(session)

    with pytest.raises(MeshUnavailableError):
        await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")


@pytest.mark.asyncio
async def test_silence_gives_up_at_the_first_reply_deadline() -> None:
    """A node marked reachable that never declared a queryable must not hang a request."""
    # Kept short only so the worker thread does not hold up interpreter shutdown; the
    # deadline being asserted is 0.2s, an order of magnitude below it.
    session = SlowSession(delay=2.0)
    client = _client(session, first_reply_timeout=0.2)

    started = time.monotonic()
    with pytest.raises(MeshUnavailableError):
        await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")

    assert time.monotonic() - started < 1.0, "did not honour the first-reply deadline"


@pytest.mark.asyncio
async def test_transport_error_is_mesh_unavailable() -> None:
    session = FakeSession(raises=RuntimeError("session closed"))
    client = _client(session)

    with pytest.raises(MeshUnavailableError):
        await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")


@pytest.mark.asyncio
async def test_absent_session_is_mesh_unavailable() -> None:
    """A Scheduler whose Zenoh session failed to open must fall back, not crash."""
    client = _client(None)

    with pytest.raises(MeshUnavailableError):
        await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")


@pytest.mark.asyncio
async def test_zenoh_level_reply_error_is_a_node_failure_not_mesh_unavailable() -> None:
    """A `reply_err` is unsigned and any mesh peer can send it (decision D13).

    This used to assert MeshUnavailableError, which lets the caller fall back to
    HTTP -- so whoever could inject a `reply_err` chose the transport. Our node
    never sends one; it is treated like any other unauthenticated reply.
    """
    session = FakeSession([FakeReplyError()])
    client = _client(session)

    with pytest.raises(MeshNodeError) as excinfo:
        await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")
    assert excinfo.value.status == 502


@pytest.mark.asyncio
async def test_node_error_reply_is_not_mesh_unavailable() -> None:
    """The node answered. Falling back to HTTP would hide a real 404 behind a retry."""
    session = FakeSession([FakeReply(signed(encode_error, "model 'nope' not found", status=404))])
    client = _client(session)

    with pytest.raises(MeshNodeError) as excinfo:
        await client.infer(node_id=NODE_ID, token=TOKEN, model="nope", prompt="q")

    assert excinfo.value.status == 404
    assert "not found" in str(excinfo.value)


@pytest.mark.asyncio
async def test_streaming_yields_chunks_in_order_then_stops() -> None:
    session = FakeSession(
        [
            FakeReply(signed(encode_chunk, 0, "Hel")),
            FakeReply(signed(encode_chunk, 1, "lo")),
            FakeReply(signed(encode_chunk, 2, "!")),
            FakeReply(signed(encode_done)),
        ]
    )
    client = _client(session)

    stream = await client.open_stream(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p")
    chunks = [chunk async for chunk in stream]

    assert chunks == ["Hel", "lo", "!"]


@pytest.mark.asyncio
async def test_streaming_with_no_reply_is_mesh_unavailable_before_any_chunk() -> None:
    """Fallback is only safe before bytes have been sent, so it must surface here."""
    session = FakeSession([])
    client = _client(session)

    with pytest.raises(MeshUnavailableError):
        await client.open_stream(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p")


@pytest.mark.asyncio
async def test_streaming_error_before_any_chunk_is_a_node_error() -> None:
    session = FakeSession([FakeReply(signed(encode_error, "model 'nope' not found", status=404))])
    client = _client(session)

    with pytest.raises(MeshNodeError) as excinfo:
        await client.open_stream(node_id=NODE_ID, token=TOKEN, model="nope", prompt="p")

    assert excinfo.value.status == 404


@pytest.mark.asyncio
async def test_streaming_error_after_a_chunk_propagates() -> None:
    """Once a chunk is out there is no falling back; the error must reach the caller."""
    session = FakeSession(
        [
            FakeReply(signed(encode_chunk, 0, "partial")),
            FakeReply(signed(encode_error, "ollama died", status=500)),
        ]
    )
    client = _client(session)

    stream = await client.open_stream(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p")
    seen: list[str] = []
    with pytest.raises(MeshNodeError):
        async for chunk in stream:
            seen.append(chunk)

    assert seen == ["partial"]


@pytest.mark.asyncio
async def test_stream_ending_without_done_is_not_silently_truncated() -> None:
    """A stream that just stops must not look like a clean completion.

    If it did, a node killed mid-generation would return a truncated answer that the
    caller had no way to tell from a complete one.
    """
    session = FakeSession([FakeReply(signed(encode_chunk, 0, "half an ans"))])
    client = _client(session)

    stream = await client.open_stream(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p")
    seen: list[str] = []
    with pytest.raises(MeshNodeError):
        async for chunk in stream:
            seen.append(chunk)

    assert seen == ["half an ans"]


@pytest.mark.asyncio
async def test_out_of_order_chunks_are_still_delivered() -> None:
    """Zenoh gives no reply-ordering guarantee. Dropping a chunk would be worse.

    The client notices and logs; it does not reorder. See the note in
    `specs/node-reachability.md`.
    """
    session = FakeSession(
        [
            FakeReply(signed(encode_chunk, 1, "second")),
            FakeReply(signed(encode_chunk, 0, "first")),
            FakeReply(signed(encode_done)),
        ]
    )
    client = _client(session)

    stream = await client.open_stream(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p")
    chunks = [chunk async for chunk in stream]

    assert chunks == ["second", "first"]


@pytest.mark.asyncio
async def test_malformed_reply_does_not_crash_the_caller() -> None:
    """Garbage from a node must present as a failure, not an unhandled exception.

    A node failure exactly, never MeshUnavailableError: a present reply is never
    silence, and "unavailable" falls back to HTTP, so whoever sent the garbage would
    pick the transport (D13). Accepting either type could not tell them apart
    (M-42e8c65710).
    """
    session = FakeSession([FakeReply(b"not json")])
    client = _client(session)

    with pytest.raises(MeshNodeError) as failed:
        await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")
    assert not isinstance(failed.value, MeshUnavailableError)


@pytest.mark.asyncio
async def test_concurrent_requests_do_not_interfere() -> None:
    """Each query gets its own reply stream; the bridge must not share state."""
    client_a = _client(FakeSession([FakeReply(signed(encode_result, "llama3", "A"))]))
    client_b = _client(FakeSession([FakeReply(signed(encode_result, "llama3", "B"))]))

    results = await asyncio.gather(
        client_a.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="a"),
        client_b.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="b"),
    )

    assert [r["response"] for r in results] == ["A", "B"]


class _AnswersEachPrompt:
    """One session answering every query with its own prompt, signed for its nonce."""

    def __init__(self) -> None:
        self.calls = 0

    def get(self, selector: str, *args: Any, **kwargs: Any) -> Iterator[object]:
        self.calls += 1
        prompt = json.loads(kwargs["payload"])["prompt"]
        return iter(_bind([FakeReply(signed(encode_result, "llama3", prompt.upper()))], kwargs))


@pytest.mark.asyncio
async def test_concurrent_requests_on_one_client_do_not_interfere() -> None:
    """The test above gives each request its own client and session, so state held
    inside ONE client -- a nonce, a queue -- was never shared (M-9081782e9d,
    M-1079e1e751). Here one client carries three queries at once."""
    session = _AnswersEachPrompt()
    client = _client(session)

    results = await asyncio.gather(
        *(
            client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt=p)
            for p in ("a", "b", "c")
        )
    )

    assert session.calls == 3
    assert [r["response"] for r in results] == ["A", "B", "C"]


# --- stranded workers: the drain must stop when the caller gives up ----------
#
# `_start_query` parks a `to_thread` worker on the blocking reply iterator. When
# the caller gave up -- first-reply timeout, abandoned stream, post-first-reply
# failure -- that worker used to keep consuming into an orphaned queue until the
# FULL query timeout (120s): one stray thread plus queue per affected request.


class _BlockingReceiver:
    """Stand-in for zenoh's query receiver: an iterator with a thread-safe close().

    A bare generator cannot stand in here: ``generator.close()`` raises
    ``ValueError`` when the generator is mid-``next()`` on the drain thread --
    exactly the state a blocked worker produces -- and production ``abandon()``
    treats that as a refused close. Real zenoh receivers close safely from any
    thread, so this object closes by signalling the same event the iterator
    polls, and the generator exits on its next tick.
    """

    def __init__(self, iterator: Iterator[object], stop: threading.Event) -> None:
        self._iterator = iterator
        self._stop = stop

    def close(self) -> None:
        self._stop.set()

    def __iter__(self) -> "_BlockingReceiver":
        return self

    def __next__(self) -> object:
        return next(self._iterator)


class ClosableBlockingSession:
    """Yields nothing useful, blocks until closed, and records being closed.

    The generator yields `None` placeholders so the drain loop keeps cycling
    (they carry no `.ok` sample and are skipped), which is exactly the shape of
    a real zenoh receiver that will keep a blocked query alive until someone
    cancels it.
    """

    def __init__(self) -> None:
        self.closed = threading.Event()
        self._close_requested = threading.Event()

    def get(self, selector: str, *args: Any, **kwargs: Any) -> _BlockingReceiver:
        def generator() -> Iterator[None]:
            try:
                while not self._close_requested.wait(0.01):
                    yield None
            finally:
                self.closed.set()

        return _BlockingReceiver(generator(), self._close_requested)

    def close(self) -> None:
        """The handle `abandon()` looks for on the receiver."""
        self._close_requested.set()


class ChunkThenBlockSession(ClosableBlockingSession):
    """One real chunk first, then blocks -- the mid-stream abandonment case."""

    def get(self, selector: str, *args: Any, **kwargs: Any) -> _BlockingReceiver:
        first = _bind([FakeReply(signed(encode_chunk, 0, "first"))], kwargs)[0]

        def generator() -> Iterator[object]:
            try:
                yield first
                while not self._close_requested.wait(0.01):
                    yield None
            finally:
                self.closed.set()

        return _BlockingReceiver(generator(), self._close_requested)


class _RecordingDrainTasks(set[asyncio.Task[None]]):
    """`_drain_tasks`, remembering every task ever added to it.

    The module discards a drain task from the set when it finishes, so the set alone
    cannot tell "every task settled" from "no task was ever registered": a client
    that stopped registering its drains passed every abandonment test below
    (M-0b211d459c).
    """

    def __init__(self) -> None:
        super().__init__()
        self.added: list[asyncio.Task[None]] = []

    def add(self, task: asyncio.Task[None]) -> None:
        self.added.append(task)
        super().add(task)


@pytest.fixture(autouse=True)
def _record_drain_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mic, "_drain_tasks", _RecordingDrainTasks())


async def _await_drain_tasks_settled(known_before: set[asyncio.Task[None]]) -> None:
    """Poll until every drain task created by this test has finished."""
    drains = mic._drain_tasks
    assert isinstance(drains, _RecordingDrainTasks)
    created = [task for task in drains.added if task not in known_before]
    assert created, "no drain task was registered, so 'all settled' would be vacuous"
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if all(task.done() for task in created):
            return
        await asyncio.sleep(0.01)
    pending = [task for task in created if not task.done()]
    assert not pending, "drain tasks are still running after abandonment"


@pytest.mark.asyncio
async def test_first_reply_timeout_abandons_the_query_promptly() -> None:
    session = ClosableBlockingSession()
    client = _client(session, first_reply_timeout=0.1)

    known_before = set(mic._drain_tasks)
    started = time.monotonic()

    with pytest.raises(MeshUnavailableError):
        await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")

    # The underlying query was CLOSED, not left running to its 120s timeout.
    assert session.closed.wait(timeout=1.0), "reply iterator was never closed"
    await _await_drain_tasks_settled(known_before)

    elapsed = time.monotonic() - started
    assert elapsed < 5.0, f"stray lifetime was {elapsed}s; must be well below 120s"


@pytest.mark.asyncio
async def test_abandoning_a_mesh_stream_closes_the_underlying_query() -> None:
    """A stream the caller walks away from must not strand its drain worker."""
    session = ChunkThenBlockSession()
    client = _client(session, first_reply_timeout=2.0)

    known_before = set(mic._drain_tasks)
    stream = await client.open_stream(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p")
    first_chunk = await stream.__anext__()
    assert first_chunk == "first"

    await stream.aclose()

    assert session.closed.wait(timeout=1.0), "abandoned stream did not close its iterator"
    await _await_drain_tasks_settled(known_before)


@pytest.mark.asyncio
async def test_closing_the_dispatch_stream_releases_the_underlying_query() -> None:
    """Explicit close of the dispatch stream releases the worker immediately.

    A bare `break` out of an `async for` cannot promise this -- Python finalizes
    abandoned async generators lazily through GC -- so the real consumer
    (`sse_generator`) closes the stream in its own `finally`, and that is the
    contract pinned here.
    """
    from scheduler.core.node_dispatch import open_inference_stream

    session = ChunkThenBlockSession()
    registry = MagicMock()
    registry.is_mesh_reachable.return_value = True
    registry.get_node_token.return_value = TOKEN
    settings = MagicMock()
    settings.mesh_inference_enabled = True

    known_before = set(mic._drain_tasks)
    stream = await open_inference_stream(
        registry=registry,
        settings=settings,
        mesh_client=_client(session, first_reply_timeout=2.0),
        node_id=NODE_ID,
        ip_address="127.0.0.1",
        model="llama3",
        prompt="p",
    )

    seen: list[str] = []
    async for chunk in stream:
        seen.append(chunk)
        break

    assert seen == ["first"]

    await stream.aclose()

    assert session.closed.wait(timeout=1.0), "explicit close did not release the underlying query"
    await _await_drain_tasks_settled(known_before)


class ErrorFirstSession(ClosableBlockingSession):
    """An immediate node failure -- the after-contact error case."""

    def get(self, selector: str, *args: Any, **kwargs: Any) -> _BlockingReceiver:
        first = _bind([FakeReply(signed(encode_error, "ollama died", status=500))], kwargs)[0]

        def generator() -> Iterator[object]:
            try:
                yield first
                # Stay open until the CLIENT closes the receiver, like a real query.
                # Ending on its own after one item set `closed` whether or not the
                # client ever abandoned the drain, so this test could not fail
                # (audit finding M-398343dbde).
                while not self._close_requested.wait(0.01):
                    yield None
            finally:
                self.closed.set()

        return _BlockingReceiver(generator(), self._close_requested)


@pytest.mark.asyncio
async def test_node_error_after_the_first_reply_releases_the_worker_too() -> None:
    """A failure answered AFTER contact must abandon its own drain."""
    session = ErrorFirstSession()
    client = _client(session, first_reply_timeout=2.0)

    known_before = set(mic._drain_tasks)
    with pytest.raises(MeshNodeError):
        await client.open_stream(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p")

    assert session.closed.wait(timeout=1.0), "error path did not close the underlying query"
    await _await_drain_tasks_settled(known_before)


@pytest.mark.asyncio
async def test_open_mesh_streams_do_not_starve_the_default_executor() -> None:
    """Long-lived mesh drains must not occupy the loop's shared thread pool.

    Each query parked a worker in asyncio's DEFAULT executor for its whole life, and
    that pool also runs getaddrinfo -- so enough open streams stalled DNS for every
    HTTP dispatch, including the HTTP fallback a failing mesh relies on (audit
    finding M-ac2102ed05). With a two-worker default pool and two open streams, a DNS
    lookup must still complete.
    """
    from concurrent.futures import ThreadPoolExecutor

    loop = asyncio.get_running_loop()
    small = ThreadPoolExecutor(max_workers=2)
    loop.set_default_executor(small)
    sessions = [ClosableBlockingSession(), ClosableBlockingSession()]
    known_before = set(mic._drain_tasks)
    tasks = [
        asyncio.create_task(
            _client(s, first_reply_timeout=5.0).open_stream(
                node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p"
            )
        )
        for s in sessions
    ]
    await asyncio.sleep(0.2)  # both drains are now parked
    try:
        await asyncio.wait_for(loop.getaddrinfo("localhost", 80), timeout=2.0)
    finally:
        for t in tasks:
            t.cancel()
        for s in sessions:
            s._close_requested.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await _await_drain_tasks_settled(known_before)


# Audit findings M-2fc5114bc2, M-2588951942, M-cbe0a8412c, M-f380481fc5: paths that
# ended a query -- success, a first reply that is an error, a cancelled wait, a
# stream failing after its first chunk -- without abandoning the drain, so the
# worker kept consuming the reply iterator until Zenoh's own timeout.


class ItemsThenBlockSession(ClosableBlockingSession):
    """Yields the given replies, then stays open until the CLIENT closes it.

    Bounded at 3s -- far past the 1s the tests wait for `closed` -- so a client that
    never closes fails the assertion instead of leaving a drain thread that blocks
    interpreter exit.
    """

    def __init__(self, items: list[Any]) -> None:
        super().__init__()
        self._items = items

    def get(self, selector: str, *args: Any, **kwargs: Any) -> _BlockingReceiver:
        items = _bind(list(self._items), kwargs)

        def generator() -> Iterator[object]:
            try:
                yield from items
                deadline = time.monotonic() + 3.0
                while not self._close_requested.wait(0.01) and time.monotonic() < deadline:
                    yield None
            finally:
                self.closed.set()

        return _BlockingReceiver(generator(), self._close_requested)


@pytest.mark.asyncio
async def test_a_successful_infer_closes_its_query() -> None:
    session = ItemsThenBlockSession([FakeReply(signed(encode_result, "llama3", "Paris"))])
    known_before = set(mic._drain_tasks)

    result = await _client(session, first_reply_timeout=2.0).infer(
        node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q"
    )

    assert result["response"] == "Paris"
    assert session.closed.wait(timeout=1.0), "a completed infer left its query draining"
    await _await_drain_tasks_settled(known_before)


@pytest.mark.asyncio
async def test_a_reply_err_as_the_first_reply_closes_the_query() -> None:
    session = ItemsThenBlockSession([FakeReplyError()])
    known_before = set(mic._drain_tasks)

    # MeshNodeError, not MeshUnavailableError, since D13 stopped trusting reply_err.
    with pytest.raises(MeshNodeError):
        await _client(session, first_reply_timeout=2.0).infer(
            node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q"
        )

    assert session.closed.wait(timeout=1.0), "a reply_err first reply left its query draining"
    await _await_drain_tasks_settled(known_before)


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [RecursionError, ValueError, TypeError, RuntimeError])
async def test_any_failure_verifying_a_present_reply_is_a_502_not_unavailable(
    monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    """The drain's own layer of D13, independent of what verify_reply catches.

    A reply arrived, so whatever verifying it raises is a node failure. Only
    MeshReplyError used to be; anything else reached the catch-all as
    MeshUnavailableError, the one outcome that permits the HTTP fallback.
    """

    def explode(*args: Any, **kwargs: Any) -> NoReturn:
        raise error("verification blew up")

    monkeypatch.setattr("scheduler.core.mesh_inference_client.verify_reply", explode)
    session = FakeSession([FakeReply(signed(encode_result, "llama3", "Paris"))])

    with pytest.raises(MeshNodeError) as excinfo:
        await _client(session).infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q")
    assert excinfo.value.status == 502


class _FailingReceiver:
    """A reply iterator whose transport fails on the first read, and records close().

    Its `__next__` raising ends the drain, so nothing but the client's own
    `abandon()` ever calls `close()` -- which is what this double observes.
    """

    def __init__(self) -> None:
        self.closed = threading.Event()

    def __iter__(self) -> "_FailingReceiver":
        return self

    def __next__(self) -> NoReturn:
        raise RuntimeError("zenoh transport dropped mid-query")

    def close(self) -> None:
        self.closed.set()


@pytest.mark.asyncio
async def test_a_failing_drain_as_the_first_reply_closes_the_query() -> None:
    """The M-2588951942 branch: a drain failure abandons like a timeout does.

    Restores the coverage the D13 rename removed: that test now feeds a reply_err,
    which takes the MeshNodeError branch, so nothing reached this one.
    """
    receiver = _FailingReceiver()
    session = MagicMock()
    session.get.return_value = receiver
    known_before = set(mic._drain_tasks)

    with pytest.raises(MeshUnavailableError, match="transport dropped"):
        await _client(session, first_reply_timeout=2.0).infer(
            node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q"
        )

    assert receiver.closed.wait(timeout=1.0), "a failed drain left its query open"
    await _await_drain_tasks_settled(known_before)


@pytest.mark.asyncio
async def test_cancelling_the_first_reply_wait_closes_the_query() -> None:
    session = ItemsThenBlockSession([])
    known_before = set(mic._drain_tasks)

    task = asyncio.create_task(
        _client(session, first_reply_timeout=10.0).infer(
            node_id=NODE_ID, token=TOKEN, model="llama3", prompt="q"
        )
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert session.closed.wait(timeout=1.0), "a cancelled caller left its query draining"
    await _await_drain_tasks_settled(known_before)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ending", "raised"),
    [
        pytest.param(
            FakeReply(signed(encode_error, "ollama died", 500)), MeshNodeError, id="node-error"
        ),
        pytest.param(FakeReplyError(), MeshNodeError, id="reply-err"),
        pytest.param(FakeReply(signed(encode_done)), StopAsyncIteration, id="done"),
    ],
)
async def test_a_stream_ending_after_its_first_chunk_closes_the_query_itself(
    ending: Any, raised: type[BaseException]
) -> None:
    """No aclose() from the caller: the stream that ended abandons its own drain."""
    session = ItemsThenBlockSession([FakeReply(signed(encode_chunk, 0, "first")), ending])
    known_before = set(mic._drain_tasks)

    stream = await _client(session, first_reply_timeout=2.0).open_stream(
        node_id=NODE_ID, token=TOKEN, model="llama3", prompt="p"
    )
    assert await stream.__anext__() == "first"
    with pytest.raises(raised):
        await stream.__anext__()

    assert session.closed.wait(timeout=1.0), "an ended stream left its query draining"
    await _await_drain_tasks_settled(known_before)
