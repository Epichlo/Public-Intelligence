"""Abandoning a mesh query ends it, over a real router (M-fd32561365).

`_QueryBridge.abandon()` stopped the drain by calling `close` or `cancel` on the
reply handler, and zenoh 1.x's handler has neither, so it did nothing but cancel an
asyncio task that cannot interrupt the worker thread. An abandoned stream kept its
drain worker consuming the node's chunks into an orphaned queue until the node
finished or the query timed out. The query now carries a `zenoh.CancellationToken`,
and abandoning cancels it, which ends the reply iterator at once.
"""

import asyncio
import time
from collections.abc import AsyncGenerator, Iterator
from typing import Any

import pytest
from node.models import InferenceRequest
from scheduler.core.mesh_inference_client import MeshInferenceClient
from test_mesh_inference_e2e import NODE_ID, TOKEN, FakeOllama, MeshHarness


class _SlowOllama(FakeOllama):
    """A long answer, produced slowly: 200 chunks over about ten seconds."""

    async def generate_stream(self, request: InferenceRequest) -> AsyncGenerator[str, None]:
        self.seen.append(request)
        for i in range(200):
            await asyncio.sleep(0.05)
            yield f"t{i} "


class _WatchedSession:
    """The real session, with each query's reply iterator instrumented.

    The asyncio task wrapping a drain is cancelled at once either way; it is the
    worker THREAD iterating the replies that kept running, so that is what is timed.
    """

    def __init__(self, session: Any) -> None:
        self._session = session
        self.iterations: list[dict[str, Any]] = []

    def get(self, *args: Any, **kwargs: Any) -> Any:
        handler = self._session.get(*args, **kwargs)
        record: dict[str, Any] = {"pulled": 0, "ended": None}
        self.iterations.append(record)

        return _Replies(handler, record)


class _Replies:
    """Iterates like zenoh's Handler and, like it, has no `close` or `cancel`."""

    def __init__(self, handler: Any, record: dict[str, Any]) -> None:
        self._it = iter(handler)
        self._record = record

    def __iter__(self) -> Iterator[Any]:
        return self

    def __next__(self) -> Any:
        try:
            reply = next(self._it)
        except BaseException:
            self._record["ended"] = time.monotonic()
            raise
        self._record["pulled"] += 1
        return reply


@pytest.mark.asyncio
async def test_closing_a_stream_early_ends_its_reply_iterator() -> None:
    async with MeshHarness(_SlowOllama()) as harness:
        watched = _WatchedSession(harness.scheduler_session)
        client = MeshInferenceClient(watched, first_reply_timeout=10.0, timeout=20.0)
        stream = await client.open_stream(
            node_id=NODE_ID, token=TOKEN, model="llama3", prompt="tell me everything"
        )
        closed_at = time.monotonic()
        await stream.aclose()

        record = watched.iterations[0]
        deadline = closed_at + 3.0
        while record["ended"] is None and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        ended, pulled = record["ended"], record["pulled"]

    assert ended is not None, (
        f"the abandoned query kept draining the node's stream ({pulled} replies pulled)"
    )
