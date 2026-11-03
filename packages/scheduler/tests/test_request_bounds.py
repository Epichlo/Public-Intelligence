"""Requester-supplied inference payloads are bounded before they are forwarded.

The gateway accepted a prompt, a message list, message content and a model name of
any size, and max_tokens of any sign; each was relayed to a node or written to the
usage table as-is (audit findings M-ec18da20c6, M-0f244935d5, M-e4b3bb1de8,
M-2cdcc5070b).
"""

import pytest
from pydantic import ValidationError

from scheduler.api.batch import BatchItemRequest
from scheduler.models.inference import MAX_MODEL_NAME_CHARS, MAX_PROMPT_CHARS, InferenceRequest
from scheduler.models.openai import MAX_MESSAGES, ChatCompletionRequest

HUGE = "x" * (MAX_PROMPT_CHARS + 1)
LONG_MODEL = "m" * (MAX_MODEL_NAME_CHARS + 1)


def chat(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {"model": "llama3", "messages": [{"role": "user", "content": "hi"}]}
    body.update(overrides)
    return body


def test_a_normal_chat_request_is_accepted() -> None:
    req = ChatCompletionRequest.model_validate(chat(max_tokens=256))
    assert req.max_tokens == 256


@pytest.mark.parametrize(
    "overrides",
    [
        {"messages": [{"role": "user", "content": HUGE}]},
        {"messages": [{"role": "user", "content": "hi"}] * (MAX_MESSAGES + 1)},
        {"messages": []},
        {"model": LONG_MODEL},
        {"model": ""},
        {"max_tokens": 0},
        {"max_tokens": -5},
        {"max_tokens": 10**9},
    ],
    ids=[
        "huge-content",
        "too-many-messages",
        "no-messages",
        "long-model",
        "empty-model",
        "zero-max-tokens",
        "negative-max-tokens",
        "huge-max-tokens",
    ],
)
def test_oversized_or_nonsense_chat_requests_are_refused(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ChatCompletionRequest.model_validate(chat(**overrides))


def test_the_combined_message_content_is_bounded() -> None:
    """Each message under the per-message limit, the total over it.

    The messages are joined into one prompt, so a per-message bound alone lets a
    request through at MAX_MESSAGES times the prompt limit.
    """
    half = "x" * (MAX_PROMPT_CHARS // 2 + 1)
    messages = [{"role": "user", "content": half}, {"role": "user", "content": half}]
    with pytest.raises(ValidationError, match="combined message content"):
        ChatCompletionRequest.model_validate(chat(messages=messages))


def test_the_proxy_infer_prompt_and_model_are_bounded() -> None:
    with pytest.raises(ValidationError):
        InferenceRequest(model="llama3", prompt=HUGE)
    with pytest.raises(ValidationError):
        InferenceRequest(model=LONG_MODEL, prompt="hi")
    assert InferenceRequest(model="llama3", prompt="x" * MAX_PROMPT_CHARS)


def test_the_batch_prompt_and_model_are_bounded() -> None:
    with pytest.raises(ValidationError):
        BatchItemRequest(custom_id="a", model="llama3", prompt=HUGE)
    with pytest.raises(ValidationError):
        BatchItemRequest(custom_id="a", model=LONG_MODEL, prompt="hi")
