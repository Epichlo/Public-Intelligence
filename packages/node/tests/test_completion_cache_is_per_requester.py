"""Tenant B is never served tenant A's memoised answer (M-0b5158c955, decision D22).

Every request the Scheduler relays to `/infer` carries the same node token, so the
memo could not tell tenants apart. A stored answer served to B revealed that someone
had asked A's exact question, through its content and through the reply's speed. The
Scheduler now sends `cache_scope`, a per-node pseudonym of the tenant, and the memo
keys on it. A request without one is not memoised at all: fail closed, so a caller
that does not say whose request it is cannot share an answer with anyone.
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from node.core.completion_cache import CompletionCache
from node.main import app
from node.models import InferenceRequest

SCOPE_A = "a" * 64
SCOPE_B = "b" * 64


def _ollama() -> AsyncMock:
    """Answers each call with its own text, so who received which answer is visible."""
    ollama = AsyncMock()
    calls = iter(range(1, 100))

    async def generate(request: InferenceRequest) -> MagicMock:
        response = MagicMock(spec=["model", "response"])
        response.model = request.model
        response.response = f"answer #{next(calls)}"
        return response

    ollama.generate.side_effect = generate
    return ollama


def _ask(bodies: list[dict[str, Any]]) -> tuple[list[str], int]:
    ollama = _ollama()
    with (
        patch("node.main.Runtime", return_value=AsyncMock()),
        TestClient(app) as client,
    ):
        app.state.ollama_client = ollama
        app.state.completion_cache = CompletionCache()
        answers = []
        for body in bodies:
            response = client.post("/infer", json={"model": "llama3", **body})
            assert response.status_code == 200, response.text
            answers.append(response.json()["response"])
    return answers, ollama.generate.await_count


def test_tenant_b_never_gets_tenant_as_cached_answer() -> None:
    answers, calls = _ask(
        [
            {"prompt": "the same question", "cache_scope": SCOPE_A},
            {"prompt": "the same question", "cache_scope": SCOPE_B},
        ]
    )
    assert answers == ["answer #1", "answer #2"]
    assert calls == 2, "B's ask must reach Ollama, not A's stored answer"


def test_one_tenants_repeat_is_still_memoised() -> None:
    """The positive control: scoping must not turn the memo off for everyone."""
    answers, calls = _ask([{"prompt": "same", "cache_scope": SCOPE_A}] * 2)
    assert answers == ["answer #1", "answer #1"]
    assert calls == 1


def test_a_request_with_no_scope_is_never_memoised() -> None:
    """Fail closed: an unscoped answer is neither stored nor served from the memo."""
    answers, calls = _ask(
        [
            {"prompt": "same", "cache_scope": SCOPE_A},
            {"prompt": "same"},
            {"prompt": "same"},
        ]
    )
    assert answers == ["answer #1", "answer #2", "answer #3"]
    assert calls == 3


def test_the_cache_itself_keys_on_the_scope() -> None:
    cache = CompletionCache()
    cache.insert("llama3", "q", "for A", scope=SCOPE_A)
    assert cache.lookup("llama3", "q", scope=SCOPE_A) == "for A"
    assert cache.lookup("llama3", "q", scope=SCOPE_B) is None


@pytest.mark.parametrize("bad", ["", "x" * 129, 7, True])
def test_the_scope_is_bounded(bad: object) -> None:
    with pytest.raises(ValidationError):
        InferenceRequest(model="llama3", prompt="hi", cache_scope=bad)  # type: ignore[arg-type]
