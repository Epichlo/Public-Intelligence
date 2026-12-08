"""A metered completion writes neither the prompt nor the completion to any log.

`tests/test_metering_privacy.py` checked this by searching `UsageMeter`'s source for
the text `usage.<field>`, which misses another variable name, `getattr`, a
`model_dump()`, a module-level helper, and every log line outside that one class
(M-32a814470b). This drives the real gateway, metering included, with a marker in
the prompt and another in the node's answer, and reads every log record the request
produced: stdlib records at DEBUG, structlog events, and anything printed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import test_metering_and_accrual as metering

client = metering.client
key_pair = metering.key_pair
auth = metering.auth

PROMPT_MARKER = "prompt-marker-5d1e"
ANSWER_MARKER = "answer-marker-9b2c"


def _chat(client: TestClient, auth: dict[str, str], *, stream: bool) -> int:
    response = client.post(
        "/v1/chat/completions",
        headers=auth,
        json={
            "model": "llama3",
            "messages": [{"role": "user", "content": f"Say {PROMPT_MARKER}"}],
            "stream": stream,
        },
    )
    status: int = response.status_code
    return status


async def _stream() -> AsyncIterator[str]:
    for token in (ANSWER_MARKER, " and more"):
        yield token


@pytest.mark.parametrize("stream", [False, True], ids=["completion", "stream"])
def test_a_metered_request_logs_no_request_content(
    client: TestClient,
    auth: dict[str, str],
    stream: bool,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level("DEBUG")
    with (
        structlog.testing.capture_logs() as events,
        patch(
            "scheduler.api.openai.infer_once",
            new=AsyncMock(return_value={"response": f"{ANSWER_MARKER} done"}),
        ),
        patch(
            "scheduler.api.openai.open_inference_stream",
            new=AsyncMock(return_value=_stream()),
        ),
    ):
        assert _chat(client, auth, stream=stream) == 200

    meter = cast(FastAPI, client.app).state.usage_meter
    assert len(meter.recent()) == 1, "the request was not metered, so nothing was tested"
    printed = capsys.readouterr()
    logged = "\n".join([caplog.text, *map(str, events), printed.out, printed.err])
    assert "usage_recorded" in logged, "the meter's own log line was not captured"
    assert PROMPT_MARKER not in logged
    assert ANSWER_MARKER not in logged
