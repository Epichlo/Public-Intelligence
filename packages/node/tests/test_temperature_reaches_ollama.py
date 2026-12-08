"""A requested `temperature` reaches Ollama as `options.temperature` (M-cfea309e1b).

The gateway accepted `temperature` and nothing forwarded it, so `temperature: 0`
still sampled. This is the node's half: the request model, the Ollama client and
the HTTP `/infer` memo. Spec: specs/temperature-reaches-ollama.md.
"""

import math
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
    return Settings(ollama_host="http://localhost:11434", node_id="node-temperature")


def _generated(text: str = "ok") -> MagicMock:
    response = MagicMock()
    response.model = "llama3"
    response.response = text
    return response


@pytest.mark.anyio
async def test_generate_sends_temperature_beside_num_predict() -> None:
    raw = AsyncMock()
    raw.generate.return_value = _generated()

    await OllamaClient(_settings(), client=raw).generate(
        InferenceRequest(model="llama3", prompt="hi", max_tokens=7, temperature=0.25)
    )

    raw.generate.assert_awaited_once_with(
        model="llama3", prompt="hi", options={"num_predict": 7, "temperature": 0.25}
    )


@pytest.mark.anyio
async def test_generate_stream_sends_temperature() -> None:
    raw = AsyncMock()

    async def chunks() -> AsyncIterator[dict[str, Any]]:
        yield {"model": "llama3", "response": "a", "done": True}

    raw.generate.return_value = chunks()

    async for _ in OllamaClient(_settings(), client=raw).generate_stream(
        InferenceRequest(model="llama3", prompt="hi", stream=True, temperature=0.0)
    ):
        pass

    raw.generate.assert_awaited_once_with(
        model="llama3", prompt="hi", stream=True, options={"temperature": 0.0}
    )


@pytest.mark.parametrize("bad", [-0.01, 2.01, math.nan, math.inf, -math.inf, True, "1"])
def test_temperature_is_bounded_like_openai(bad: object) -> None:
    with pytest.raises(ValidationError):
        InferenceRequest(model="llama3", prompt="hi", temperature=bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("good", [0, 0.0, 1, 2.0])
def test_the_edges_of_the_range_are_accepted(good: float) -> None:
    assert InferenceRequest(model="llama3", prompt="hi", temperature=good).temperature == good


def _post_all(bodies: list[dict[str, Any]]) -> list[float | None]:
    ollama = AsyncMock()
    ollama.generate.return_value = _generated("answer")
    with (
        patch("node.main.Runtime", return_value=AsyncMock()),
        TestClient(app) as client,
    ):
        app.state.ollama_client = ollama
        app.state.completion_cache = CompletionCache()
        for body in bodies:
            # One requester (D22): an unscoped request is never memoised.
            scoped = {**body, "cache_scope": "one-requester"}
            assert client.post("/infer", json=scoped).status_code == 200
    return [call.args[0].temperature for call in ollama.generate.await_args_list]


def test_the_memo_keys_on_temperature() -> None:
    """A greedy answer is not the answer to a default-sampling ask, nor the reverse."""
    sent = _post_all(
        [
            {"model": "llama3", "prompt": "same", "temperature": 0},
            {"model": "llama3", "prompt": "same", "temperature": 0},
            {"model": "llama3", "prompt": "same"},
            {"model": "llama3", "prompt": "same"},
        ]
    )
    assert sent == [0.0, None], "each repeat is memoised, under its own temperature"


def test_a_sampled_request_is_never_memoised() -> None:
    """temperature > 0 asks for a fresh sample each time; a stored one is not that."""
    sent = _post_all([{"model": "llama3", "prompt": "same", "temperature": 0.7}] * 2)
    assert sent == [0.7, 0.7]
