"""Leaving and coming back is not a way out of canary quarantine (decision D1).

`CanaryVerifier` keys its verdict on node id and is deliberately not told when a
node leaves (`CanaryProber.check_one_node` prunes only its own cursor). If any
departure path cleared the verdict, a quarantined host could unregister itself --
which `DELETE /nodes/{id}` allows with its own credential -- re-register, and be
dispatched to again. This drives that sequence through the real app.
"""

from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient

from scheduler.core.canary import CANARIES
from scheduler.core.config import Settings, get_settings
from scheduler.main import create_app

FLEET = {"X-Network-Auth-Token": "fleet-secret"}
SELF = {**FLEET, "X-Node-Credential": "cred-a"}
NODE = {
    "node_id": "node-a",
    "hostname": "host-a",
    "ip_address": "10.0.0.1",
    "region": "us-east-1",
    "gpu": {"name": "NVIDIA A100", "vram_total_gb": 80.0, "vram_available_gb": 60.0},
    "cpu_cores": 32,
    "ram_total_gb": 128.0,
    "available_models": ["llama-3"],
}


@pytest.fixture
async def setup() -> AsyncGenerator[tuple[AsyncClient, object], None]:
    app = create_app()
    settings = Settings(network_auth_token="fleet-secret")
    app.dependency_overrides[get_settings] = lambda: settings
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c, app


async def test_a_quarantined_node_stays_quarantined_after_it_re_registers(
    setup: tuple[AsyncClient, object],
) -> None:
    client, app = setup
    canary = app.state.canary  # type: ignore[attr-defined]

    assert (await client.post("/nodes/register", json=NODE, headers=SELF)).status_code == 201
    for i in range(canary.failures_before_quarantine):
        canary.record("node-a", CANARIES[i % len(CANARIES)], "")
    assert canary.is_quarantined("node-a")
    schedule = {"model_name": "llama-3"}
    assert (await client.post("/schedule", json=schedule, headers=FLEET)).status_code == 404

    assert (await client.delete("/nodes/node-a", headers=SELF)).status_code == 204
    assert (await client.post("/nodes/register", json=NODE, headers=SELF)).status_code == 201

    assert canary.is_quarantined("node-a"), "re-registering released a quarantined node"
    r = await client.post("/schedule", json=schedule, headers=FLEET)
    assert r.status_code == 404, f"a quarantined node was scheduled after re-registering: {r.text}"
