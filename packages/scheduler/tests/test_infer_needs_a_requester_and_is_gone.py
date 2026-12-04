"""D20: the Scheduler's `POST /infer` no longer serves a fleet-token holder.

Every admitted node holds the fleet token (D9), so `/infer` let any node spend any
other host's GPU with no tenant, no rate limit and no metering (M-c1343d1cbd). It
duplicated `/v1/chat/completions`, which already does selection, dispatch, tenant
scoping, rate limiting and metering, so it is removed: 410 Gone with a pointer, and
behind the same requester credential as the gateway, so the fleet token alone is
refused before anything is said about the route.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER
from scheduler.core.config import Settings, get_settings
from scheduler.main import create_app
from scheduler.models.heartbeat import Heartbeat
from scheduler.models.node import GPUInfo, Node

FLEET = "fleet-token-d20"
BODY = {"model": "llama3", "prompt": "hi"}


@pytest.fixture(scope="module")
def key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def client(key: rsa.RSAPrivateKey) -> TestClient:
    public = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    app = create_app(jwt_public_key=public)
    app.dependency_overrides[get_settings] = lambda: Settings(network_auth_token=FLEET)
    # A node that could serve the request, with a live heartbeat (see _live_heartbeat).
    app.state.registry._nodes["n1"] = Node(
        node_id="n1",
        hostname="h",
        ip_address="10.0.0.5",
        region="r",
        gpu=GPUInfo(name="g", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=8,
        ram_total_gb=32.0,
        available_models=["llama3"],
    )
    asyncio.run(app.state.registry.update_heartbeat(_live_heartbeat("n1")))
    return TestClient(app)


def _bearer(key: rsa.RSAPrivateKey) -> dict[str, str]:
    now = datetime.now(UTC)
    claims = {
        "sub": "u",
        "tenant_id": "tenant-a",
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    return {"Authorization": f"Bearer {jwt.encode(claims, key, algorithm='RS256')}"}


def test_the_fleet_token_alone_is_refused(client: TestClient) -> None:
    dispatch = AsyncMock()
    with patch("httpx.AsyncClient.post", new=dispatch):
        response = client.post("/infer", json=BODY, headers={"X-Network-Auth-Token": FLEET})
    assert dispatch.await_count == 0
    assert response.status_code == 401, response.text


def test_no_credential_is_refused(client: TestClient) -> None:
    assert client.post("/infer", json=BODY).status_code == 401


def test_a_requester_is_told_the_route_is_gone_and_nothing_runs(
    client: TestClient, key: rsa.RSAPrivateKey
) -> None:
    dispatch = AsyncMock()
    with patch("httpx.AsyncClient.post", new=dispatch):
        response = client.post("/infer", json=BODY, headers=_bearer(key))
    assert dispatch.await_count == 0
    assert response.status_code == 410, response.text
    assert "/v1/chat/completions" in response.json()["detail"]


def test_any_body_gets_the_pointer_not_a_validation_error(
    client: TestClient, key: rsa.RSAPrivateKey
) -> None:
    # A caller sending the old body with stream=true, or nothing at all, learns where
    # to go instead of reading a 422 about a schema that no longer matters.
    for body in ({**BODY, "stream": True}, {}):
        assert client.post("/infer", json=body, headers=_bearer(key)).status_code == 410


def _live_heartbeat(node_id: str) -> Heartbeat:
    """A fresh heartbeat, so the fixture node is a real dispatch candidate.

    Without one, node selection on the pre-D20 route found no candidate and answered
    404 before anything dispatched, so "nothing dispatched" proved nothing. With it,
    the old route reaches httpx: the fleet-token test fails on `dispatch.await_count`
    (1 != 0), which is why the dispatch count is asserted before the status.
    """
    return Heartbeat(
        node_id=node_id,
        timestamp=datetime.now(tz=UTC),
        status="online",
        queue_length=0,
        cpu_utilization=0.0,
        ram_available_gb=16.0,
        gpu_utilization=0.0,
        vram_available_gb=20.0,
    )
