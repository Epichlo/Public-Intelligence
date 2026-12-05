"""The official `openai` Python SDK works against the gateway.

The gateway is "OpenAI-compatible", and the client that claim is about is this
one. ROADMAP recorded SDK results that were run by hand once and lived in no test,
which the independent verifier refused as evidence. This runs the pinned SDK
against a real Scheduler process and a real Node process, the way a developer
would: `OpenAI(base_url=..., api_key=<their credential>)`.

One machine, loopback, the stand-in Ollama. See specs/openai-sdk-in-the-gate.md.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import tempfile
from collections.abc import AsyncGenerator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import patch

import httpx2  # the SDK's own HTTP library; it comes with the openai pin
import jwt
import openai
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER
from scheduler.core.node_dispatch import NodeDispatchError, TokenStream
from scheduler.main import create_app
from scheduler.models.node import GPUInfo, Node

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "verify_walkthrough.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_walkthrough_for_sdk", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


walkthrough = _load()
MODEL = walkthrough.SPOOF_MODEL
SPOOF_PREFIX = f"[spoof-ollama:{MODEL}:"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX process signalling; UNVERIFIED on Windows"
)


@pytest.fixture(scope="module")
def network() -> Iterator[Any]:
    """A Scheduler, a Node and the stand-in Ollama as real processes, with a credential."""
    with tempfile.TemporaryDirectory(prefix="pi-openai-sdk-") as scratch:
        walk = walkthrough.Walkthrough(Path(scratch), None, MODEL)
        try:
            walk.make_signing_key()
            walk.start_spoof_ollama()
            walk.start_scheduler()
            walk.start_node()
            walk.step_2_registers_with_real_hardware()
            walk.step_3_developer_gets_a_credential()
            yield walk
        finally:
            walk.stop_all()


@pytest.fixture
def client(network: Any) -> Iterator[openai.OpenAI]:
    # No retries: a refusal has to be the gateway's first answer, not the SDK's third.
    with openai.OpenAI(
        base_url=f"{network.scheduler_url}/v1",
        api_key=network.requester_token,
        max_retries=0,
        timeout=60,
    ) as sdk:
        yield sdk


def test_the_sdk_under_test_is_the_pinned_one() -> None:
    """A result recorded against "the SDK" means this version; the pin is the claim."""
    pyproject = (REPO_ROOT / "packages" / "scheduler" / "pyproject.toml").read_text(
        encoding="utf-8"
    )

    assert f'"openai=={openai.__version__}"' in pyproject


def test_models_list_names_the_model_the_host_serves(client: openai.OpenAI) -> None:
    listed = [model.id for model in client.models.list()]

    assert MODEL in listed


def test_a_chat_completion_returns_the_models_text(client: openai.OpenAI) -> None:
    completion = client.chat.completions.create(
        model=MODEL, messages=[{"role": "user", "content": "Say hello."}]
    )

    content = completion.choices[0].message.content
    assert content is not None
    assert content.startswith(SPOOF_PREFIX)
    assert "num_predict" not in content, "no max_tokens asked, so no cap is sent"
    assert completion.choices[0].finish_reason == "stop"
    assert completion.model == MODEL
    assert completion.usage is not None
    assert completion.usage.completion_tokens > 0


def test_a_streamed_chat_completion_delivers_the_same_text_in_pieces(
    client: openai.OpenAI,
) -> None:
    stream = client.chat.completions.create(
        model=MODEL, messages=[{"role": "user", "content": "Say hello."}], stream=True
    )

    pieces: list[str] = []
    finish_reasons: list[str] = []
    for chunk in stream:
        for choice in chunk.choices:
            if choice.delta.content:
                pieces.append(choice.delta.content)
            if choice.finish_reason:
                finish_reasons.append(choice.finish_reason)

    text = "".join(pieces)
    assert len(pieces) > 1, "one piece is not a stream"
    assert text.startswith(SPOOF_PREFIX)
    assert '"response"' not in text and "data:" not in text
    assert finish_reasons == ["stop"]


@pytest.fixture
def own_tenant_client(network: Any) -> Iterator[openai.OpenAI]:
    """A client on its own tenant, so its requests do not spend the shared bucket."""
    status, text = walkthrough.http(
        "POST",
        f"{network.scheduler_url}/v1/credentials",
        headers=network.operator_headers(),
        body={"tenant_id": "sdk-max-tokens", "ttl_hours": 1},
    )
    assert status == 201, text
    with openai.OpenAI(
        base_url=f"{network.scheduler_url}/v1",
        api_key=json.loads(text)["token"],
        max_retries=0,
        timeout=60,
    ) as sdk:
        yield sdk


def test_max_tokens_reaches_ollama_as_num_predict(own_tenant_client: openai.OpenAI) -> None:
    """The cap the playground relies on (D17) arrives at Ollama, not just the gateway.

    The stand-in Ollama echoes the `options.num_predict` it received. The gateway
    used to accept `max_tokens` and forward nothing, so nothing was capped.
    """
    completion = own_tenant_client.chat.completions.create(
        model=MODEL, messages=[{"role": "user", "content": "Be brief."}], max_tokens=7
    )
    streamed = own_tenant_client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "Be brief, streamed."}],
        max_tokens=9,
        stream=True,
    )
    text = "".join(c.choices[0].delta.content or "" for c in streamed if c.choices)

    assert "[num_predict=7]" in (completion.choices[0].message.content or "")
    assert "[num_predict=9]" in text


def test_temperature_reaches_ollama(own_tenant_client: openai.OpenAI) -> None:
    """The stand-in Ollama echoes the `options.temperature` it received (M-cfea309e1b).

    The gateway used to accept `temperature` and forward nothing, so `0` still sampled.
    """
    completion = own_tenant_client.chat.completions.create(
        model=MODEL, messages=[{"role": "user", "content": "Be exact."}], temperature=0
    )
    streamed = own_tenant_client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "Be exact, streamed."}],
        temperature=1.25,
        stream=True,
    )
    text = "".join(c.choices[0].delta.content or "" for c in streamed if c.choices)

    assert "[temperature=0.0]" in (completion.choices[0].message.content or "")
    assert "[temperature=1.25]" in text


def test_a_model_nobody_serves_raises_with_a_message_that_names_it(
    client: openai.OpenAI,
) -> None:
    """404 `model_not_found` (decision D16), which the SDK does not retry."""
    with pytest.raises(openai.NotFoundError) as caught:
        client.chat.completions.create(
            model="no-such-model", messages=[{"role": "user", "content": "hi"}]
        )

    assert caught.value.code == "model_not_found"
    assert caught.value.param == "model"
    assert "no-such-model" in caught.value.message


def test_a_key_that_is_not_a_credential_raises_an_authentication_error(network: Any) -> None:
    with (
        openai.OpenAI(
            base_url=f"{network.scheduler_url}/v1", api_key="not-a-credential", max_retries=0
        ) as stranger,
        pytest.raises(openai.AuthenticationError),
    ):
        stranger.models.list()


# --- a failure after the stream has opened ---------------------------------
#
# In process, because it needs a node that fails part-way and the stand-in Ollama
# does not. The SDK is still the real one: only its HTTP transport is swapped for
# one that calls the app directly.


def _requester_key() -> tuple[rsa.RSAPrivateKey, str]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = (
        private.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    return private, public_pem


def test_a_stream_that_fails_part_way_raises_in_the_sdk() -> None:
    """The gateway's `error` event is one the SDK raises on, not text it yields."""
    received, error = asyncio.run(_stream_from_a_node_that_fails_part_way())

    assert received == ["Paris"], "tokens sent before the failure are the developer's"
    assert "stream broke off" in str(error)


async def _stream_from_a_node_that_fails_part_way() -> tuple[list[str], openai.APIError]:
    private, public_pem = _requester_key()
    now = datetime.now(UTC)
    credential = jwt.encode(
        {
            "sub": "u",
            "tenant_id": "tenant-a",
            "iat": now,
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "exp": now + timedelta(minutes=10),
        },
        private,
        algorithm="RS256",
    )
    app = create_app(jwt_public_key=public_pem)
    app.state.registry._nodes["node-1"] = Node(
        node_id="node-1",
        hostname="host-1",
        ip_address="10.0.0.5",
        region="us-east",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=16,
        ram_total_gb=64.0,
        available_models=["llama3"],
    )

    async def _tokens() -> AsyncGenerator[str, None]:
        yield "Paris"
        raise NodeDispatchError("The compute node's stream broke off.", status=502)

    async def _nothing_to_release() -> None:
        return None

    async def _open(**_: Any) -> TokenStream:
        return TokenStream(_tokens(), _nothing_to_release)

    received: list[str] = []
    async with (
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://gateway.test"
        ) as transport,
        openai.AsyncOpenAI(
            base_url="http://gateway.test/v1",
            api_key=credential,
            http_client=transport,
            max_retries=0,
        ) as sdk,
    ):
        with (
            patch("scheduler.api.openai.open_inference_stream", new=_open),
            pytest.raises(openai.APIError) as caught,
        ):
            stream = await sdk.chat.completions.create(
                model="llama3", messages=[{"role": "user", "content": "hi"}], stream=True
            )
            async for chunk in stream:
                received.extend(c.delta.content for c in chunk.choices if c.delta.content)

    return received, caught.value
