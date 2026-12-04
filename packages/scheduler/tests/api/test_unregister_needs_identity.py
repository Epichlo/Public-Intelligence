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


def _node(node_id: str) -> dict[str, object]:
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
    still_there = await client.get(
        "/nodes/node-a", headers={**FLEET, "X-Operator-Token": "op-secret"}
    )
    assert still_there.status_code == 200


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


async def test_another_node_cannot_rewrite_a_nodes_model_catalogue(client: AsyncClient) -> None:
    """PUT /nodes/{id}/models took the fleet token alone, which every node holds, so
    any node could unadvertise or misadvertise another (audit finding M-b9bdbb4ba7)."""
    body = {"available_models": ["not-really-served"]}
    as_b = await client.put(
        "/nodes/node-a/models", json=body, headers={**FLEET, "X-Node-Credential": "cred-b"}
    )
    assert as_b.status_code == 403
    fleet_only = await client.put("/nodes/node-a/models", json=body, headers=FLEET)
    assert fleet_only.status_code == 403
    as_a = await client.put(
        "/nodes/node-a/models", json=body, headers={**FLEET, "X-Node-Credential": "cred-a"}
    )
    assert as_a.status_code == 200
    assert as_a.json()["available_models"] == ["not-really-served"]


async def test_a_catalogue_update_for_an_unknown_node_is_still_404(client: AsyncClient) -> None:
    r = await client.put(
        "/nodes/ghost/models",
        json={"available_models": []},
        headers={**FLEET, "X-Node-Credential": "x"},
    )
    assert r.status_code == 404


def _hb(node_id: str) -> dict[str, object]:
    from datetime import UTC, datetime

    return {
        "node_id": node_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "status": "online",
        "queue_length": 0,
        "cpu_utilization": 1.0,
        "ram_available_gb": 8.0,
        "gpu_utilization": 1.0,
        "vram_available_gb": 60.0,
    }


async def test_another_node_cannot_post_a_heartbeat_for_a_node(client: AsyncClient) -> None:
    """POST /heartbeat trusted the body's node_id, so any fleet-token holder could forge
    another node's free VRAM or status and steer dispatch (audit finding M-c7914160fe)."""
    forged = await client.post(
        "/heartbeat", json=_hb("node-a"), headers={**FLEET, "X-Node-Credential": "cred-b"}
    )
    assert forged.status_code == 403
    own = await client.post(
        "/heartbeat", json=_hb("node-a"), headers={**FLEET, "X-Node-Credential": "cred-a"}
    )
    assert own.status_code == 200


async def test_a_heartbeat_for_an_unknown_node_is_still_404(client: AsyncClient) -> None:
    # 404 is what tells a node to re-register after a Scheduler restart (ROADMAP 1.6).
    r = await client.post(
        "/heartbeat", json=_hb("ghost"), headers={**FLEET, "X-Node-Credential": "x"}
    )
    assert r.status_code == 404
