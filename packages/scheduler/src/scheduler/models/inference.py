"""Scheduler-side inference request and result models."""

from pydantic import BaseModel, Field

# Bounds on requester-supplied text, which is relayed to a node verbatim. Generous
# against any real prompt (~50k tokens), far below a payload meant to exhaust memory.
MAX_PROMPT_CHARS = 200_000
MAX_MODEL_NAME_CHARS = 256


class InferenceRequest(BaseModel):
    """Request forwarded to a selected Node."""

    model: str = Field(min_length=1, max_length=MAX_MODEL_NAME_CHARS)
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)
    stream: bool = False


class InferenceResponse(BaseModel):
    """Result returned by a Node inference API."""

    model: str
    response: str
