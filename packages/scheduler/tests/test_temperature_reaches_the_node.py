"""`temperature` leaves the Scheduler on every dispatch path (M-cfea309e1b).

The gateway validated nothing about `temperature` and then dropped it, so a caller
asking for `temperature: 0` got Ollama's default sampling. These pin the gateway's
bound and what each path sends to the node. The node's half is in the node suite;
the stand-in Ollama end-to-end is in `tests/test_openai_sdk.py` and
`tests/test_max_tokens_over_http_e2e.py`. Spec: specs/temperature-reaches-ollama.md.
"""

from __future__ import annotations

import math
from typing import Any

import pytest
from pi_shared.mesh_protocol import MeshInferenceRequest
from pydantic import ValidationError

from scheduler.core import node_dispatch
from scheduler.core.mesh_protocol import encode_done, encode_result, verify_request
from scheduler.models.openai import ChatCompletionRequest
from tests.test_max_tokens_reaches_the_node import _capture, _Registry, _settings
from tests.test_mesh_inference_client import NODE_ID, TOKEN, FakeReply, FakeSession, _client, signed


def _request(**extra: Any) -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {"model": "m", "messages": [{"role": "user", "content": "hi"}], **extra}
    )


def test_absent_temperature_is_absent_not_an_invented_default() -> None:
    """It defaulted to 1.0, which nothing sent; absent now means Ollama's own default."""
    assert _request().temperature is None


@pytest.mark.parametrize("bad", [-0.01, 2.01, math.nan, math.inf, -math.inf, True, "0.5"])
def test_temperature_outside_openais_range_is_refused(bad: object) -> None:
    with pytest.raises(ValidationError):
        _request(temperature=bad)


@pytest.mark.parametrize("good", [0, 0.0, 0.7, 2])
def test_temperature_inside_the_range_is_kept(good: float) -> None:
    assert _request(temperature=good).temperature == good


@pytest.mark.asyncio
@pytest.mark.parametrize("temperature", [0.0, 0.7, None])
async def test_http_non_streaming_sends_temperature(
    monkeypatch: pytest.MonkeyPatch, temperature: float | None
) -> None:
    sent = _capture(monkeypatch, stream=False)

    await node_dispatch.infer_once(
        registry=_Registry(mesh=False),
        settings=_settings(),
        mesh_client=None,
        node_id="n",
        ip_address="10.0.0.5",
        model="m",
        prompt="p",
        temperature=temperature,
    )

    assert sent[0].get("temperature") == temperature
    assert ("temperature" in sent[0]) is (temperature is not None)


@pytest.mark.asyncio
@pytest.mark.parametrize("temperature", [0.0, 0.7, None])
async def test_http_streaming_sends_temperature(
    monkeypatch: pytest.MonkeyPatch, temperature: float | None
) -> None:
    sent = _capture(monkeypatch, stream=True)

    stream = await node_dispatch.open_inference_stream(
        registry=_Registry(mesh=False),
        settings=_settings(),
        mesh_client=None,
        node_id="n",
        ip_address="10.0.0.5",
        model="m",
        prompt="p",
        temperature=temperature,
    )
    await stream.aclose()

    assert sent[0].get("temperature") == temperature
    assert ("temperature" in sent[0]) is (temperature is not None)


def _sent_envelope(session: FakeSession) -> MeshInferenceRequest:
    payload = session.calls[0]["payload"]
    return verify_request(payload, node_id=NODE_ID, token=TOKEN)


@pytest.mark.asyncio
async def test_dispatch_signs_temperature_into_the_mesh_request() -> None:
    session = FakeSession([FakeReply(signed(encode_result, "m", "x"))])

    await node_dispatch.infer_once(
        registry=_Registry(mesh=True),
        settings=_settings(),
        mesh_client=_client(session),
        node_id=NODE_ID,
        ip_address="127.0.0.1",
        model="m",
        prompt="q",
        temperature=0.3,
    )

    assert _sent_envelope(session).temperature == 0.3


@pytest.mark.asyncio
async def test_dispatch_signs_temperature_into_the_mesh_stream_request() -> None:
    session = FakeSession([FakeReply(signed(encode_done))])

    stream = await node_dispatch.open_inference_stream(
        registry=_Registry(mesh=True),
        settings=_settings(),
        mesh_client=_client(session),
        node_id=NODE_ID,
        ip_address="127.0.0.1",
        model="m",
        prompt="q",
        temperature=1.5,
    )
    await stream.aclose()

    assert _sent_envelope(session).temperature == 1.5
