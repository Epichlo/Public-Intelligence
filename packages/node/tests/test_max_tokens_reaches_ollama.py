"""A requested `max_tokens` reaches Ollama as `options.num_predict` (independent verifier).

The gateway accepted `max_tokens` and nothing forwarded it, so the playground's
1024-token cap (D17) bounded nothing. This is the node's half: the HTTP `/infer`
route and the Ollama client. The mesh path is pinned over a real router in
`tests/test_mesh_inference_e2e.py`, and the whole stack in `tests/test_openai_sdk.py`.
"""

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from node.clients import OllamaClient
from node.core.completion_cache import CompletionCache
from node.core.configuration import Settings
from node.main import app
from node.models import InferenceRequest


def _settings() -> Settings:
    return Settings(ollama_host="http://localhost:11434", node_id="node-max-tokens")


def _generated(text: str = "ok") -> MagicMock:
    response = MagicMock()
    response.model = "llama3"
    response.response = text
    return response


@pytest.mark.anyio
async def test_generate_sends_num_predict() -> None:
    raw = AsyncMock()
    raw.generate.return_value = _generated()

    await OllamaClient(_settings(), client=raw).generate(
        InferenceRequest(model="llama3", prompt="hi", max_tokens=7)
    )

    raw.generate.assert_awaited_once_with(model="llama3", prompt="hi", options={"num_predict": 7})


@pytest.mark.anyio
async def test_generate_stream_sends_num_predict() -> None:
    raw = AsyncMock()

    async def chunks() -> AsyncIterator[dict[str, Any]]:
        yield {"model": "llama3", "response": "a", "done": True}

    raw.generate.return_value = chunks()

    async for _ in OllamaClient(_settings(), client=raw).generate_stream(
        InferenceRequest(model="llama3", prompt="hi", stream=True, max_tokens=7)
    ):
        pass

    raw.generate.assert_awaited_once_with(
        model="llama3", prompt="hi", stream=True, options={"num_predict": 7}
    )


@pytest.mark.anyio
async def test_no_max_tokens_sends_no_options() -> None:
    """Absent is Ollama's own default, not a cap of ours."""
    raw = AsyncMock()
    raw.generate.return_value = _generated()

    await OllamaClient(_settings(), client=raw).generate(
        InferenceRequest(model="llama3", prompt="hi")
    )

    raw.generate.assert_awaited_once_with(model="llama3", prompt="hi")


@pytest.mark.parametrize("bad", [0, -1, 131_073, True])
def test_max_tokens_is_bounded_like_the_gateway(bad: object) -> None:
    with pytest.raises(ValidationError):
        InferenceRequest(model="llama3", prompt="hi", max_tokens=bad)  # type: ignore[arg-type]


def test_http_infer_forwards_max_tokens_and_the_memo_keys_on_it() -> None:
    """A capped answer must not be served to an uncapped asker, or the reverse."""
    ollama = AsyncMock()
    ollama.generate.return_value = _generated("capped")
    with (
        patch("node.main.Runtime", return_value=AsyncMock()),
        TestClient(app) as client,
    ):
        app.state.ollama_client = ollama
        app.state.completion_cache = CompletionCache()

        # One requester (D22): an unscoped request is never memoised.
        scope = {"cache_scope": "one-requester"}
        for body in (
            {"model": "llama3", "prompt": "same", "max_tokens": 7, **scope},
            {"model": "llama3", "prompt": "same", "max_tokens": 7, **scope},
            {"model": "llama3", "prompt": "same", **scope},
        ):
            assert client.post("/infer", json=body).status_code == 200

    sent = [call.args[0].max_tokens for call in ollama.generate.await_args_list]
    assert sent == [7, None], "the repeat is memoized; the uncapped ask is not served from it"
