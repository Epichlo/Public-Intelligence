"""Scheduler-side inference request and result models."""

from typing import Literal

from pydantic import BaseModel, Field

# Bounds on requester-supplied text, which is relayed to a node verbatim. Generous
# against any real prompt (~50k tokens), far below a payload meant to exhaust memory.
MAX_PROMPT_CHARS = 200_000
MAX_MODEL_NAME_CHARS = 256


class InferenceRequest(BaseModel):
    """Request forwarded to a selected Node."""

    model: str = Field(min_length=1, max_length=MAX_MODEL_NAME_CHARS)
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)
    # `/infer` answers with one JSON object, so a request for a stream is refused (422)
    # rather than silently answered whole (M-152da858a7). Streams are served by
    # `/v1/chat/completions`.
    stream: Literal[False] = False


class InferenceResponse(BaseModel):
    """Result returned by a Node inference API."""

    model: str
    response: str
