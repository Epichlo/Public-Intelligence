"""The Scheduler's HTTP dial to a node is never built to honour HTTP_PROXY (D21).

The body of that dial is a requester's prompt. Only the root
`tests/test_loopback_never_proxied.py` caught `trust_env=True` forced into
`node_dispatch`; this suite passed with it. These pin the client node_dispatch
builds, on both the non-streaming and the streaming dial. D19 already refuses a
plain-HTTP node off the local network, so every node these dial is local.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from scheduler.core import node_dispatch
from tests.test_max_tokens_reaches_the_node import _Registry, _settings


def _record_clients(monkeypatch: pytest.MonkeyPatch, *, stream: bool) -> list[dict[str, Any]]:
    """Patch node_dispatch's AsyncClient; record the kwargs each one is built with."""
    built: list[dict[str, Any]] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        if stream:
            return httpx.Response(200, content=b'data: {"response": "x", "done": true}\n\n')
        return httpx.Response(200, json={"model": "m", "response": "x"})

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        built.append(dict(kwargs))
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr("scheduler.core.node_dispatch.httpx.AsyncClient", factory)
    return built


@pytest.mark.asyncio
@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "::1"])
async def test_the_non_streaming_dial_does_not_trust_the_environment(
    monkeypatch: pytest.MonkeyPatch, ip: str
) -> None:
    built = _record_clients(monkeypatch, stream=False)

    await node_dispatch.infer_once(
        registry=_Registry(mesh=False),
        settings=_settings(),
        mesh_client=None,
        node_id="n",
        ip_address=ip,
        model="m",
        prompt="p",
    )

    assert [b.get("trust_env") for b in built] == [False]


@pytest.mark.asyncio
@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "::1"])
async def test_the_streaming_dial_does_not_trust_the_environment(
    monkeypatch: pytest.MonkeyPatch, ip: str
) -> None:
    built = _record_clients(monkeypatch, stream=True)

    stream = await node_dispatch.open_inference_stream(
        registry=_Registry(mesh=False),
        settings=_settings(),
        mesh_client=None,
        node_id="n",
        ip_address=ip,
        model="m",
        prompt="p",
    )
    await stream.aclose()

    assert [b.get("trust_env") for b in built] == [False]
