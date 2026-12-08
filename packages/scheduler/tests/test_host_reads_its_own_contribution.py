"""A node reads its own contribution with its own credential (decision D15).

D11 put usage behind the operator token, which no host holds, so a host's dashboard
could never show what the host's machine had done.
"""

import pytest
from fastapi.testclient import TestClient

from scheduler.core.config import Settings, get_settings
from scheduler.core.metering import UsageRecord
from scheduler.main import create_app
from scheduler.models.node import GPUInfo, Node

FLEET = "fleet-token-for-tests"
OPERATOR = "operator-token-for-tests"
CREDENTIAL = {"node-1": "credential-of-node-1", "node-2": "credential-of-node-2"}


def _register(client: TestClient, node_id: str, credential: str | None) -> None:
    node = Node(
        node_id=node_id,
        hostname=f"{node_id}.local",
        ip_address="127.0.0.1",
        region="us-east",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=16,
        ram_total_gb=64.0,
        available_models=["llama3"],
    )
    headers = {"X-Network-Auth-Token": FLEET}
    if credential is not None:
        headers["X-Node-Credential"] = credential
    assert (
        client.post("/nodes/register", json=node.model_dump(), headers=headers).status_code == 201
    )


@pytest.fixture
async def client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        network_auth_token=FLEET, operator_token=OPERATOR
    )
    client = TestClient(app)
    for node_id, credential in CREDENTIAL.items():
        _register(client, node_id, credential)
    await app.state.usage_meter.record(
        UsageRecord(
            request_id="chatcmpl-1",
            tenant_id="tenant-secret-name",
            node_id="node-1",
            model="llama3",
            prompt_tokens=7,
            completion_tokens=11,
            duration_seconds=1.5,
        )
    )
    await app.state.usage_meter.record(
        UsageRecord(request_id="chatcmpl-2", tenant_id="t", node_id="node-2", model="llama3")
    )
    await app.state.ledger.record_host_contribution(
        node_id="node-1", vram_gb=24.0, duration_seconds=1.5, ram_gb=64.0
    )
    return client


def test_a_node_reads_its_own_figures(client: TestClient) -> None:
    response = client.get(
        "/nodes/node-1/contribution",
        headers={"X-Network-Auth-Token": FLEET, "X-Node-Credential": CREDENTIAL["node-1"]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["node_id"] == "node-1"
    assert body["credits_contributed"] > 0
    assert body["credits_are_redeemable"] is False
    assert body["totals"]["requests"] == 1
    assert body["totals"]["completion_tokens"] == 11
    assert body["totals_window"] == "recent"
    assert [r["request_id"] for r in body["recent"]] == ["chatcmpl-1"]


def test_the_records_do_not_name_the_tenant(client: TestClient) -> None:
    response = client.get(
        "/nodes/node-1/contribution",
        headers={"X-Network-Auth-Token": FLEET, "X-Node-Credential": CREDENTIAL["node-1"]},
    )

    assert "tenant_id" not in response.json()["recent"][0]
    assert "tenant-secret-name" not in response.text


@pytest.mark.parametrize(
    ("node_id", "credential"),
    [
        ("node-1", CREDENTIAL["node-2"]),  # another node's credential
        ("node-1", None),  # none at all
        ("node-1", ""),  # empty
        ("node-1", FLEET),  # the fleet token is not a node's identity
        ("node-1", OPERATOR),  # nor is the operator's, on this header
        ("no-such-node", CREDENTIAL["node-1"]),  # unknown id: same answer, no oracle
    ],
)
def test_anyone_else_is_refused(client: TestClient, node_id: str, credential: str | None) -> None:
    headers = {"X-Network-Auth-Token": FLEET}
    if credential is not None:
        headers["X-Node-Credential"] = credential

    response = client.get(f"/nodes/{node_id}/contribution", headers=headers)

    assert response.status_code == 403
    assert "credits_contributed" not in response.text


def test_the_refusal_is_the_same_for_an_unknown_node_and_a_wrong_credential(
    client: TestClient,
) -> None:
    headers = {"X-Network-Auth-Token": FLEET, "X-Node-Credential": "wrong"}

    known = client.get("/nodes/node-1/contribution", headers=headers)
    unknown = client.get("/nodes/no-such-node/contribution", headers=headers)

    # The exact status, on both. Without it this passed with no route at all: two
    # 404s carry the same body (independent verifier, e6eb4b3).
    assert known.status_code == 403
    assert unknown.status_code == 403
    assert known.json() == unknown.json()


def test_the_fleet_token_is_still_required(client: TestClient) -> None:
    response = client.get(
        "/nodes/node-1/contribution", headers={"X-Node-Credential": CREDENTIAL["node-1"]}
    )

    assert response.status_code == 401


def test_a_node_registered_without_its_own_credential_is_refused(client: TestClient) -> None:
    """Its stored credential is the fleet token, which every node holds (D9)."""
    _register(client, "legacy-node", credential=None)

    response = client.get(
        "/nodes/legacy-node/contribution",
        headers={"X-Network-Auth-Token": FLEET, "X-Node-Credential": FLEET},
    )

    assert response.status_code == 403


def test_the_operator_read_is_unchanged(client: TestClient) -> None:
    as_node = client.get(
        "/nodes/node-1/usage",
        headers={"X-Network-Auth-Token": FLEET, "X-Node-Credential": CREDENTIAL["node-1"]},
    )
    as_operator = client.get(
        "/nodes/node-1/usage",
        headers={"X-Network-Auth-Token": FLEET, "X-Operator-Token": OPERATOR},
    )

    assert as_node.status_code == 403
    assert as_operator.status_code == 200
    assert as_operator.json()["recent"][0]["tenant_id"] == "tenant-secret-name"
