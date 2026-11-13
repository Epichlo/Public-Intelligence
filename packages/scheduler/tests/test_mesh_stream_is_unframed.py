"""A completion streamed over the mesh delivers the model's text, not Ollama frames.

The node's mesh server forwards `OllamaClient.generate_stream` chunks, which are SSE
frames (`data: {...}\\n\\n`). The HTTP path unwrapped them; the mesh path handed them
to the requester as content. See specs/mesh-streams-deliver-tokens.md.
"""

import json
from collections.abc import AsyncIterator

import pytest

from scheduler.core.mesh_inference_client import MeshNodeError
from scheduler.core.node_dispatch import NodeDispatchError, _iterate_mesh_stream


def frame(response: str, *, done: bool = False) -> str:
    """One chunk exactly as node.clients.ollama.generate_stream yields it."""
    body = {"model": "llama3.2:1b", "created_at": "2026-11-13T05:33:00Z", "response": response}
    return f"data: {json.dumps({**body, 'done': done})}\n\n"


class FakeMeshStream:
    def __init__(self, chunks: list[str], error: Exception | None = None) -> None:
        self._chunks = chunks
        self._error = error
        self.closed = False

    def __aiter__(self) -> AsyncIterator[str]:
        return self._generate()

    async def _generate(self) -> AsyncIterator[str]:
        for chunk in self._chunks:
            yield chunk
        if self._error is not None:
            raise self._error

    async def aclose(self) -> None:
        self.closed = True


async def collect(stream: FakeMeshStream) -> list[str]:
    return [token async for token in _iterate_mesh_stream(stream)]


async def test_frames_become_the_text_they_carry() -> None:
    stream = FakeMeshStream([frame("Hello"), frame(" world"), frame("!"), frame("", done=True)])

    tokens = await collect(stream)

    assert "".join(tokens) == "Hello world!"
    assert not any("data:" in token or '"done"' in token for token in tokens)


async def test_whitespace_inside_a_token_survives() -> None:
    tokens = await collect(FakeMeshStream([frame("a"), frame("  \n"), frame(" b")]))

    assert "".join(tokens) == "a  \n b"


async def test_the_closing_frame_adds_nothing() -> None:
    tokens = await collect(FakeMeshStream([frame("x"), frame("", done=True)]))

    assert "".join(tokens) == "x"


async def test_bare_text_passes_through_unchanged() -> None:
    """A node that already sends text (as the e2e test's fake does) is still served."""
    tokens = await collect(FakeMeshStream(["over ", "the ", "mesh"]))

    assert tokens == ["over ", "the ", "mesh"]


async def test_text_that_merely_looks_like_json_is_not_unwrapped() -> None:
    tokens = await collect(FakeMeshStream(['{"response": "not a frame"}']))

    assert tokens == ['{"response": "not a frame"}']


async def test_a_frame_that_is_not_json_is_delivered_without_its_prefix() -> None:
    tokens = await collect(FakeMeshStream(["data: plain words\n\n"]))

    assert tokens == ["plain words"]


async def test_two_frames_in_one_chunk_are_both_read() -> None:
    tokens = await collect(FakeMeshStream([frame("a") + frame("b")]))

    assert "".join(tokens) == "ab"


async def test_a_node_error_is_still_a_dispatch_error_and_the_stream_is_closed() -> None:
    stream = FakeMeshStream([frame("partial")], error=MeshNodeError("boom", status=500))

    with pytest.raises(NodeDispatchError):
        await collect(stream)

    assert stream.closed
