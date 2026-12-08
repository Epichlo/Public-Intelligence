"""Dashboard reads need the operator token, not just the fleet token (decision D11).

Since D9 every admitted node holds the fleet token, so a fleet-token-only guard let
any node read every other node's telemetry, usage, canary evidence and inventory
(M-642ca0b9d6, M-e46b9782dd, M-b410ca7d39, M-9522e4072b, M-414fefde62).
"""

from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scheduler.core.config import Settings, get_settings
from scheduler.main import create_app
from scheduler.models.node import GPUInfo, Node

FLEET = "fleet-token-for-tests"
OPERATOR = "operator-token-for-tests"

OPERATOR_READS = [
    "/nodes/telemetry",
    "/nodes/node-1/telemetry",
    "/usage",
    "/nodes/node-1/usage",
    "/nodes/canary",
    "/status",
    # Extended by the verifier's D11 finding: the inventory names every node's
    # hostname, IP, region and GPU, and /metrics counts requests per node. Nothing
    # but the operator's dashboard and tools reads them.
    "/nodes",
    "/nodes/node-1",
    "/metrics",
]


def _client(settings: Settings) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)
    node = Node(
        node_id="node-1",
        hostname="node-1.local",
        ip_address="127.0.0.1",
        region="us-east",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=16,
        ram_total_gb=64.0,
        available_models=["llama3"],
    )
    resp = client.post(
        "/nodes/register", json=node.model_dump(), headers={"X-Network-Auth-Token": FLEET}
    )
    assert resp.status_code == 201
    cast(FastAPI, client.app).state.registry._telemetry["node-1"] = {"cpu_utilization": 12.0}
    return client


@pytest.fixture
def client() -> TestClient:
    return _client(Settings(network_auth_token=FLEET, operator_token=OPERATOR))


@pytest.mark.parametrize("path", OPERATOR_READS)
def test_the_fleet_token_alone_cannot_read_the_dashboard(client: TestClient, path: str) -> None:
    assert client.get(path, headers={"X-Network-Auth-Token": FLEET}).status_code == 403


@pytest.mark.parametrize("path", OPERATOR_READS)
def test_a_wrong_operator_token_is_refused(client: TestClient, path: str) -> None:
    headers = {"X-Network-Auth-Token": FLEET, "X-Operator-Token": "not-it"}
    assert client.get(path, headers=headers).status_code == 403


@pytest.mark.parametrize("path", OPERATOR_READS)
def test_the_operator_reads_the_dashboard(client: TestClient, path: str) -> None:
    headers = {"X-Network-Auth-Token": FLEET, "X-Operator-Token": OPERATOR}
    assert client.get(path, headers=headers).status_code == 200


@pytest.mark.parametrize("path", OPERATOR_READS)
def test_the_operator_token_does_not_replace_the_fleet_token(client: TestClient, path: str) -> None:
    assert client.get(path, headers={"X-Operator-Token": OPERATOR}).status_code == 401


@pytest.mark.parametrize("path", OPERATOR_READS)
def test_an_unset_operator_token_refuses_every_dashboard_read(path: str) -> None:
    """Fail closed: no operator token configured means nobody reads these."""
    client = _client(Settings(network_auth_token=FLEET))
    for presented in ("", "anything"):
        headers = {"X-Network-Auth-Token": FLEET, "X-Operator-Token": presented}
        assert client.get(path, headers=headers).status_code == 403
