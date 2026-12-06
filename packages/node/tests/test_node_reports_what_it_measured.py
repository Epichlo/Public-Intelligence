"""The node passes on what it was given and publishes only what it measured.

- M-77b5b3dc37: the model/prompt validator returned `v.strip()` for both fields, so
  a prompt's leading and trailing whitespace -- a completion prompt ending in a
  newline, say -- was silently changed before it reached the model.
- M-10452623bf / M-f77cd30750: every telemetry frame carried
  `gpu_utilization: 0.0` and `vram_usage_bytes: 0`, constants presented beside real
  readings. Nothing on the Scheduler reads them (GPU load travels on the heartbeat,
  measured); they are no longer published.
- M-fd97f9c8e7: an unexpected failure mid-stream became an SSE error frame and was
  never logged, so the operator had no trace of it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from node.core import telemetry as telemetry_module
from node.core.telemetry import TelemetryEmitter
from node.main import app
from node.models import InferenceRequest


def test_the_prompt_reaches_the_model_unchanged() -> None:
    request = InferenceRequest(model="  llama3 ", prompt="  Q: why?\nA:\n")
    assert request.prompt == "  Q: why?\nA:\n"
    assert request.model == "llama3"


def test_a_blank_prompt_is_still_refused() -> None:
    with pytest.raises(ValueError, match="empty"):
        InferenceRequest(model="llama3", prompt=" \n\t")


@pytest.mark.asyncio
async def test_telemetry_carries_no_constant_gpu_figures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sealed: list[dict[str, Any]] = []
    emitter = TelemetryEmitter("node-t", MagicMock(), "tok", interval=0.01)

    def capture(metrics: dict[str, Any], **_kwargs: Any) -> str:
        sealed.append(dict(metrics))
        emitter.is_running = False
        return "sealed"

    monkeypatch.setattr(telemetry_module, "seal", capture)
    emitter.is_running = True
    await asyncio.wait_for(emitter._loop(), timeout=5.0)

    assert sealed, "no frame was built"
    frame = sealed[0]
    assert "gpu_utilization" not in frame
    assert "vram_usage_bytes" not in frame
    assert {"cpu_utilization", "ram_usage_bytes", "timestamp", "node_id"} <= set(frame)


def test_an_unexpected_stream_failure_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    async def failing(*_args: Any, **_kwargs: Any) -> AsyncIterator[str]:
        yield "data: one\n\n"
        raise RuntimeError("tokenizer exploded")

    ollama = AsyncMock()
    ollama.generate_stream = MagicMock(side_effect=failing)
    runtime = AsyncMock()
    runtime.ollama_client = ollama
    runtime.scheduler_client = AsyncMock()

    with (
        patch("node.main.Runtime", return_value=runtime),
        TestClient(app) as client,
        caplog.at_level(logging.ERROR),
    ):
        response = client.post("/infer", json={"model": "m", "prompt": "hi", "stream": True})
        body = response.text

    assert '"status": 500' in body
    assert any("tokenizer exploded" in r.getMessage() for r in caplog.records), caplog.records
