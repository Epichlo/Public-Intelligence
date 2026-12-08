"""/infer refuses a prompt or model name far beyond anything the Scheduler relays.

M-ab2a0f01bb: InferenceRequest had no length bound, so one authenticated request
could hand Ollama an arbitrarily large prompt. The node's bounds sit above the
Scheduler's (200,000 characters of content, 256 of model name), so nothing the
Scheduler sends is refused.
"""

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from node.api.inference import get_ollama_client
from node.main import app
from node.models import InferenceResponse
from node.models.inference import MAX_MODEL_NAME_CHARS, MAX_PROMPT_CHARS


class _Echo:
    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, request: Any) -> InferenceResponse:
        self.calls += 1
        return InferenceResponse(model=request.model, response="ok")


@pytest.fixture
def echo() -> Iterator[tuple[TestClient, _Echo]]:
    stub = _Echo()
    app.dependency_overrides[get_ollama_client] = lambda: stub
    try:
        with patch("node.main.Runtime", return_value=AsyncMock()), TestClient(app) as client:
            yield client, stub
    finally:
        app.dependency_overrides.pop(get_ollama_client, None)


def test_an_oversized_prompt_is_refused_before_ollama(echo: tuple[TestClient, _Echo]) -> None:
    client, stub = echo
    response = client.post("/infer", json={"model": "m", "prompt": "x" * (MAX_PROMPT_CHARS + 1)})
    assert response.status_code == 422
    assert stub.calls == 0


def test_an_oversized_model_name_is_refused(echo: tuple[TestClient, _Echo]) -> None:
    client, stub = echo
    response = client.post(
        "/infer", json={"model": "m" * (MAX_MODEL_NAME_CHARS + 1), "prompt": "hi"}
    )
    assert response.status_code == 422
    assert stub.calls == 0


def test_the_largest_prompt_the_scheduler_relays_is_accepted(
    echo: tuple[TestClient, _Echo],
) -> None:
    client, stub = echo
    # 200,000 characters of content over many messages, plus "role: " prefixes.
    prompt = "\n".join(f"user: {'y' * 999}" for _ in range(200))
    response = client.post("/infer", json={"model": "m" * MAX_MODEL_NAME_CHARS, "prompt": prompt})
    assert response.status_code == 200, response.text
    assert stub.calls == 1
