"""Request models accept what clients really send and refuse what cannot be served.

- M-152da858a7: `POST /infer` accepted `stream=True` and answered with one JSON
  object anyway. The route is gone since D20 (410 Gone); its tests went with it, see
  tests/test_infer_needs_a_requester_and_is_gone.py.
- M-3f28e6c080: `ChatMessage.content` had to be a string. The OpenAI spec also allows
  `null` (an assistant turn that only made tool calls) and a list of content parts,
  and OpenAI clients send both, so replaying a real conversation was a 422.
- M-e2739c8002: uvicorn installs its own handlers on `uvicorn` and `uvicorn.access`
  with propagate=False, so its lines bypassed the JSON formatter.
"""

from __future__ import annotations

import json
import logging
import logging.config

import pytest
from pydantic import ValidationError
from uvicorn.config import LOGGING_CONFIG

from scheduler.core.logging import setup_logging
from scheduler.models.openai import ChatMessage


def test_null_content_is_an_empty_message() -> None:
    assert ChatMessage(role="assistant", content=None).content == ""


def test_text_content_parts_are_joined() -> None:
    parts = [{"type": "text", "text": "Hello, "}, {"type": "text", "text": "world"}]
    assert ChatMessage(role="user", content=parts).content == "Hello, world"


@pytest.mark.parametrize(
    "content",
    [
        [{"type": "image_url", "image_url": {"url": "https://x/y.png"}}],
        [{"type": "text"}],
        ["bare string part"],
        42,
    ],
)
def test_content_a_text_model_cannot_take_is_refused(content: object) -> None:
    with pytest.raises(ValidationError):
        ChatMessage(role="user", content=content)  # type: ignore[arg-type]


def test_uvicorn_lines_go_through_the_json_formatter(capsys: pytest.CaptureFixture[str]) -> None:
    logging.config.dictConfig(LOGGING_CONFIG)  # what `uvicorn scheduler.main:app` does first
    setup_logging("INFO")
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
        logger = logging.getLogger(name)
        assert logger.handlers == [], f"{name} kept its own handler"
        assert logger.propagate, f"{name} does not reach the root handler"
    logging.getLogger("uvicorn.access").info("GET /health 200")
    line = capsys.readouterr().out.strip().splitlines()[-1]
    assert json.loads(line)["event"] == "GET /health 200"
