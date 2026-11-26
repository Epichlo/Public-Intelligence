"""Every request path reads the injected Settings, never the global `get_settings()`.

A route that takes `Settings` by dependency and then calls `get_settings()` somewhere
inside sees two settings objects in one request: an override (a test's, or any future
per-app configuration) reaches its auth check and not its behaviour. The verifier
found three such paths after M-7763bcc197 fixed the first:

* the mesh client's timeouts (`api/nodes.py get_mesh_client`, used by
  `/v1/chat/completions` and `/infer`);
* the signing key path and the TTL cap of `POST /v1/credentials`.

Each test overrides Settings by dependency only, with values the global default does
not have, and observes the effect through the route.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER
from scheduler.core.config import Settings, get_settings
from scheduler.core.rate_limiter import TokenBucketLimiter
from scheduler.main import create_app
from scheduler.models.heartbeat import Heartbeat
from scheduler.models.node import GPUInfo, Node, NodeStatus

FLEET = "injected-fleet-token"
OPERATOR = "injected-operator-token"
NODE_ID = "node-injected-1"
# Neither is the default (120.0 and 5.0), so seeing them proves the injected object.
MESH_TIMEOUT = 33.0
FIRST_REPLY = 4.25


@pytest.fixture(scope="module")
def key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _settings(**extra: Any) -> Settings:
    return Settings(
        network_auth_token=FLEET,
        operator_token=OPERATOR,
        mesh_inference_timeout_seconds=MESH_TIMEOUT,
        mesh_inference_first_reply_timeout_seconds=FIRST_REPLY,
        **extra,
    )


def _app(key: rsa.RSAPrivateKey, settings: Settings) -> TestClient:
    assert get_settings().mesh_inference_timeout_seconds != MESH_TIMEOUT
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.jwt_public_key = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    app.state.rate_limiter = TokenBucketLimiter(capacity=50, refill_rate=50.0)
    app.state.registry._nodes[NODE_ID] = Node(
        node_id=NODE_ID,
        hostname="host-1",
        ip_address="10.0.0.5",
        region="us-east",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=16,
        ram_total_gb=64.0,
        available_models=["llama3"],
    )
    # /infer's selection needs a live heartbeat; the gateway's does not.
    app.state.registry._heartbeats[NODE_ID] = Heartbeat(
        node_id=NODE_ID,
        timestamp=datetime.now(UTC),
        status=NodeStatus.ONLINE,
        queue_length=0,
        cpu_utilization=10.0,
        ram_available_gb=32.0,
        gpu_utilization=5.0,
        vram_available_gb=20.0,
    )
    # A router with a session, so get_mesh_client builds a client.
    app.state.zenoh_router = MagicMock(session=object())
    return TestClient(app)


class _RecordingMeshClient:
    built: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, session: Any, **kwargs: Any) -> None:
        type(self).built.append(kwargs)


def _ok() -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"response": "hello", "model": "llama3"}
    resp.text = ""
    return resp


def _bearer(key: rsa.RSAPrivateKey) -> dict[str, str]:
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": "u",
            "tenant_id": "tenant-a",
            "iat": now,
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "exp": now + timedelta(minutes=10),
        },
        key,
        algorithm="RS256",
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("route", ["/v1/chat/completions", "/infer"])
def test_the_mesh_client_takes_its_timeouts_from_the_injected_settings(
    key: rsa.RSAPrivateKey, route: str
) -> None:
    client = _app(key, _settings())
    _RecordingMeshClient.built = []
    if route == "/infer":
        body: dict[str, Any] = {"model": "llama3", "prompt": "hi"}
        headers = {"X-Network-Auth-Token": FLEET}
    else:
        body = {"model": "llama3", "messages": [{"role": "user", "content": "hi"}]}
        headers = _bearer(key)
    with (
        patch("scheduler.api.nodes.MeshInferenceClient", _RecordingMeshClient),
        patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_ok())),
    ):
        response = client.post(route, json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert _RecordingMeshClient.built == [
        {"timeout": MESH_TIMEOUT, "first_reply_timeout": FIRST_REPLY}
    ], "the mesh client was built from the global settings, not the injected ones"


def _pem(tmp_path: Path, key: rsa.RSAPrivateKey) -> str:
    path = tmp_path / "signing-key"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(path)


def test_credentials_sign_with_the_injected_key_path(
    key: rsa.RSAPrivateKey, tmp_path: Path
) -> None:
    assert get_settings().jwt_private_key_path is None
    client = _app(key, _settings(jwt_private_key_path=_pem(tmp_path, key)))
    response = client.post(
        "/v1/credentials",
        json={"tenant_id": "t-1", "ttl_hours": 1},
        headers={"X-Network-Auth-Token": FLEET, "X-Operator-Token": OPERATOR},
    )
    assert response.status_code == 201, response.text
    claims = jwt.decode(
        response.json()["token"],
        key.public_key(),
        algorithms=["RS256"],
        audience=JWT_AUDIENCE,
        issuer=JWT_ISSUER,
    )
    assert claims["tenant_id"] == "t-1"


def test_credentials_cap_the_ttl_at_the_injected_maximum(
    key: rsa.RSAPrivateKey, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The global Settings get a valid key path too, so a route that read the key path
    # globally would still sign: this test then fails on the cap and only the cap. With
    # no global key path, reverting the route to `get_settings()` failed with 503 on
    # the key before the cap was reached, so the cap was never isolated.
    pem = _pem(tmp_path, key)
    monkeypatch.setenv("SCHEDULER_JWT_PRIVATE_KEY_PATH", pem)
    get_settings.cache_clear()
    try:
        assert get_settings().jwt_private_key_path == pem
        assert get_settings().credential_max_ttl_hours != 2
        client = _app(key, _settings(jwt_private_key_path=pem, credential_max_ttl_hours=2))
        response = client.post(
            "/v1/credentials",
            json={"tenant_id": "t-1", "ttl_hours": 100},
            headers={"X-Network-Auth-Token": FLEET, "X-Operator-Token": OPERATOR},
        )
    finally:
        monkeypatch.delenv("SCHEDULER_JWT_PRIVATE_KEY_PATH")
        get_settings.cache_clear()
    assert response.status_code == 201, response.text
    claims = jwt.decode(
        response.json()["token"],
        key.public_key(),
        algorithms=["RS256"],
        audience=JWT_AUDIENCE,
        issuer=JWT_ISSUER,
    )
    assert claims["exp"] - claims["iat"] == 2 * 3600
