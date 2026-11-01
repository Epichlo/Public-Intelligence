"""Unregistering a node needs proof of WHICH node, or an operator credential.

`DELETE /nodes/{id}` checked only the fleet token, which every admitted node holds
(decision D9: admission is not identity). So any node could evict any other.
Audit finding M-f0c704d41e.

Allowed: the node itself, presenting its own X-Node-Credential (graceful shutdown --
the node client already sends it on every request), or the operator, presenting
X-Operator-Token matching SCHEDULER_OPERATOR_TOKEN. Unset operator token = operator
eviction off, failing closed like every other unset credential here.
"""

from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient

from scheduler.core.config import Settings, get_settings
from scheduler.main import create_app

FLEET = {"X-Network-Auth-Token": "fleet-secret"}


def _node(node_id: str) -> dict:
    return {
        "node_id": node_id,
        "hostname": f"host-{node_id}",
        "ip_address": "10.0.0.1",
        "region": "us-east-1",
        "gpu": {"name": "NVIDIA A100", "vram_total_gb": 80.0, "vram_available_gb": 60.0},
        "cpu_cores": 32,
        "ram_total_gb": 128.0,
        "available_models": ["llama-3"],
    }


async def _client(operator_token: str | None) -> AsyncGenerator[AsyncClient, None]:
    app = create_app()
    settings = Settings(network_auth_token="fleet-secret", operator_token=operator_token)
    app.dependency_overrides[get_settings] = lambda: settings
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        for nid, cred in (("node-a", "cred-a"), ("node-b", "cred-b")):
            r = await c.post(
                "/nodes/register", json=_node(nid), headers={**FLEET, "X-Node-Credential": cred}
            )
            assert r.status_code == 201
        yield c


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    async for c in _client(operator_token="op-secret"):
        yield c


async def test_another_node_cannot_evict_a_node(client: AsyncClient) -> None:
    r = await client.delete("/nodes/node-a", headers={**FLEET, "X-Node-Credential": "cred-b"})
    assert r.status_code == 403
    assert (await client.get("/nodes/node-a", headers=FLEET)).status_code == 200


async def test_the_fleet_token_alone_cannot_evict(client: AsyncClient) -> None:
    r = await client.delete("/nodes/node-a", headers=FLEET)
    assert r.status_code == 403


async def test_a_node_can_unregister_itself(client: AsyncClient) -> None:
    r = await client.delete("/nodes/node-a", headers={**FLEET, "X-Node-Credential": "cred-a"})
    assert r.status_code == 204


async def test_the_operator_can_evict_any_node(client: AsyncClient) -> None:
    r = await client.delete("/nodes/node-a", headers={**FLEET, "X-Operator-Token": "op-secret"})
    assert r.status_code == 204


async def test_a_wrong_operator_token_is_refused(client: AsyncClient) -> None:
    r = await client.delete("/nodes/node-a", headers={**FLEET, "X-Operator-Token": "guess"})
    assert r.status_code == 403


async def test_operator_eviction_is_off_when_unconfigured() -> None:
    async for c in _client(operator_token=None):
        r = await c.delete("/nodes/node-a", headers={**FLEET, "X-Operator-Token": ""})
        assert r.status_code == 403


async def test_eviction_still_needs_the_fleet_token(client: AsyncClient) -> None:
    r = await client.delete("/nodes/node-a", headers={"X-Node-Credential": "cred-a"})
    assert r.status_code == 401
