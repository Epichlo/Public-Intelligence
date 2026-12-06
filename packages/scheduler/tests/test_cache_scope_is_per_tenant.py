"""The Scheduler tells a node whose request it is, so the node's memo is per tenant (D22).

M-0b5158c955: the node's `/infer` completion memo was keyed on (model, prompt, ...)
only, and every request the Scheduler relays arrives with the same node token. So
tenant B asking tenant A's question was served A's stored answer. That reveals that
someone asked it, by the content and by the speed of the reply.

The Scheduler now sends `cache_scope`: a per-node pseudonym of the tenant id,
HMAC-SHA256 keyed on that node's own token. The host never learns the tenant id and
cannot link one tenant across nodes. The node's half is in the node suite
(`test_completion_cache_is_per_requester.py`).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from scheduler.core import node_dispatch
from scheduler.main import app
from tests.test_max_tokens_reaches_the_node import _capture, _settings
from tests.test_openai_gateway import generate_token
from tests.test_openai_gateway import key_pair as key_pair
from tests.test_openai_gateway import setup_test_app as setup_test_app


class _Registry:
    def __init__(self, token: str | None) -> None:
        self.token = token

    def is_mesh_reachable(self, node_id: str) -> bool:
        return False

    def get_node_token(self, node_id: str) -> str | None:
        return self.token


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every /infer body the HTTP dial sends in this test. Patched once: a second
    `_capture` would wrap the first one's factory and record into the first list."""
    return _capture(monkeypatch, stream=False)


async def _scope_sent(
    sent: list[dict[str, Any]], *, requester: str | None, token: str | None = "node-tok"
) -> str:
    await node_dispatch.infer_once(
        registry=_Registry(token),
        settings=_settings(),
        mesh_client=None,
        node_id="n",
        ip_address="10.0.0.5",
        model="m",
        prompt="p",
        requester=requester,
    )
    scope = sent[-1].get("cache_scope", "<absent>")
    assert isinstance(scope, str)
    return scope


@pytest.mark.asyncio
async def test_two_tenants_get_two_scopes(sent: list[dict[str, Any]]) -> None:
    a = await _scope_sent(sent, requester="tenant-A")
    b = await _scope_sent(sent, requester="tenant-B")
    again = await _scope_sent(sent, requester="tenant-A")

    assert isinstance(a, str) and isinstance(b, str)
    assert a != b
    assert a == again, "one tenant must keep one scope, or its own repeats never hit"


@pytest.mark.asyncio
async def test_the_scope_is_a_pseudonym_not_the_tenant_id(sent: list[dict[str, Any]]) -> None:
    """The host learns neither the tenant id nor which tenants on two nodes are one."""
    on_one_node = await _scope_sent(sent, requester="tenant-A", token="node-1-tok")
    on_another = await _scope_sent(sent, requester="tenant-A", token="node-2-tok")

    assert "tenant-A" not in on_one_node
    assert on_one_node != on_another


@pytest.mark.asyncio
async def test_no_requester_or_no_node_token_sends_no_scope(sent: list[dict[str, Any]]) -> None:
    """Without both halves there is no scope, and the node then memoises nothing."""
    assert await _scope_sent(sent, requester=None) == "<absent>"
    assert await _scope_sent(sent, requester="tenant-A", token=None) == "<absent>"


def _gateway_body(private_key: rsa.RSAPrivateKey, tenant: str) -> dict[str, Any]:
    client = TestClient(app)
    with patch.object(httpx.AsyncClient, "post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = httpx.Response(200, json={"model": "llama3", "response": "x"})
        response = client.post(
            "/v1/chat/completions",
            json={"model": "llama3", "messages": [{"role": "user", "content": "same"}]},
            headers={"Authorization": f"Bearer {generate_token(private_key, tenant)}"},
        )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = mock_post.call_args.kwargs["json"]
    return body


@pytest.fixture
def private_key(key_pair: tuple[rsa.RSAPrivateKey, str]) -> Iterator[rsa.RSAPrivateKey]:
    yield key_pair[0]


def test_the_gateway_scopes_each_tenants_request(private_key: rsa.RSAPrivateKey) -> None:
    a = _gateway_body(private_key, "tenant-A")
    b = _gateway_body(private_key, "tenant-B")

    assert a["prompt"] == b["prompt"]
    assert isinstance(a.get("cache_scope"), str)
    assert isinstance(b.get("cache_scope"), str)
    assert a["cache_scope"] != b["cache_scope"]
