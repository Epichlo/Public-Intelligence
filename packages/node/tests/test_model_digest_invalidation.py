"""A changed model digest must invalidate that tag's memoized completions.

`ollama pull mistral:latest` swaps the digest behind an unchanged tag. The
completion memo is keyed on (tag, prompt), so without invalidation every
previously-seen prompt kept serving the OLD weights' text under the new
model's name -- indefinitely, because the refresh loop's name-only diff saw
no change. The refresh loop now watches tag->digest and drops a tag's
entries when its digest moves.
"""

from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from node.core.completion_cache import CompletionCache
from node.core.configuration import Settings
from node.models import ModelInfo
from node.runtime import Runtime


def _runtime_with_cache() -> tuple[Runtime, CompletionCache]:
    cache = CompletionCache()
    runtime = Runtime(
        settings=Settings(node_id="test-node", hostname="localhost", region="local"),
        scheduler_client=AsyncMock(),
        ollama_client=AsyncMock(),
        zenoh_client=MagicMock(),
        completion_cache=cache,
    )
    return runtime, cache


def _catalogue(digest: str, context_length: int = 8192) -> list[ModelInfo]:
    # Two tags, so a per-tag drop can be told apart from clearing the whole memo.
    return [
        ModelInfo(
            name="mistral:latest",
            size_gb=4.1,
            family="mistral",
            context_length=context_length,
            digest=digest,
        ),
        ModelInfo(
            name="llama3:latest",
            size_gb=4.7,
            family="llama",
            context_length=8192,
            digest="sha256:lll",
        ),
    ]


@pytest.mark.anyio
async def test_a_digest_change_drops_that_tags_memoized_completions() -> None:
    runtime, cache = _runtime_with_cache()
    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(
        return_value=_catalogue("sha256:aaa")
    )
    await runtime._refresh_model_catalogue()

    cache.insert("mistral:latest", "What is 2+2?", "answer from old weights")
    cache.insert("llama3:latest", "What is 2+2?", "llama3 is unchanged")

    # The tag was re-pulled: same name, new digest.
    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(
        return_value=_catalogue("sha256:bbb")
    )
    await runtime._refresh_model_catalogue()

    assert cache.lookup("mistral:latest", "What is 2+2?") is None
    assert cache.lookup("llama3:latest", "What is 2+2?") == "llama3 is unchanged"


@pytest.mark.anyio
async def test_an_unchanged_digest_keeps_the_memo_warm() -> None:
    runtime, cache = _runtime_with_cache()
    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(
        return_value=_catalogue("sha256:aaa")
    )
    await runtime._refresh_model_catalogue()

    cache.insert("mistral:latest", "What is 2+2?", "still valid")
    await runtime._refresh_model_catalogue()

    assert cache.lookup("mistral:latest", "What is 2+2?") == "still valid"


@pytest.mark.anyio
async def test_the_digest_alone_decides_not_the_catalogue_object() -> None:
    """A fresh catalogue, equal digests, other metadata changed: the memo stays.

    The test above hands back the same list object twice, so an identity or
    whole-record comparison would pass it too (M-a25782639e). Here every refresh
    builds new objects, and the tag's context length moves while its digest does not.
    """
    runtime, cache = _runtime_with_cache()
    cast(AsyncMock, runtime.ollama_client).list_models = AsyncMock(
        side_effect=[_catalogue("sha256:aaa"), _catalogue("sha256:aaa", context_length=32768)]
    )
    await runtime._refresh_model_catalogue()

    cache.insert("mistral:latest", "What is 2+2?", "still valid")
    await runtime._refresh_model_catalogue()

    assert cache.lookup("mistral:latest", "What is 2+2?") == "still valid"
