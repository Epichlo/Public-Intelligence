"""`/v1/models` honours the credential a developer actually holds.

It accepted only the fleet token, so an OpenAI client could chat with its key and
could not list models with it. See specs/openai-clients-can-list-models.md.
"""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER
from scheduler.core.config import Settings, get_settings
from scheduler.main import create_app
from scheduler.models.node import GPUInfo, Node

FLEET = "fleet-token-for-tests"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUBLIC_PEM = (
    KEY.public_key()
    .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    .decode()
)
PATHS = ["/v1/models", "/v1/models/llama3"]


def _token(key: rsa.RSAPrivateKey = KEY, *, hours: float = 1) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": "dev",
        "tenant_id": "tenant-a",
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "iat": now - timedelta(hours=2),
        "exp": now + timedelta(hours=hours),
    }
    return jwt.encode(claims, key, algorithm="RS256")


def _client(public_key: str | None = PUBLIC_PEM) -> TestClient:
    app = create_app(jwt_public_key=public_key)
    app.dependency_overrides[get_settings] = lambda: Settings(network_auth_token=FLEET)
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
    registered = client.post(
        "/nodes/register", json=node.model_dump(), headers={"X-Network-Auth-Token": FLEET}
    )
    assert registered.status_code == 201
    return client


@pytest.mark.parametrize("path", PATHS)
def test_a_requester_credential_lists_models(path: str) -> None:
    response = _client().get(path, headers={"Authorization": f"Bearer {_token()}"})

    assert response.status_code == 200
    assert "llama3" in response.text


@pytest.mark.parametrize("path", PATHS)
def test_the_fleet_token_still_works(path: str) -> None:
    assert _client().get(path, headers={"X-Network-Auth-Token": FLEET}).status_code == 200


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer not-a-jwt"},
        {"Authorization": f"Bearer {_token(OTHER_KEY)}"},
        {"Authorization": f"Bearer {_token(hours=-1)}"},
        {"Authorization": f"Basic {FLEET}"},
        {"Authorization": f"Bearer {FLEET}"},
        {"X-Network-Auth-Token": "wrong"},
        {"X-Network-Auth-Token": _token()},
    ],
    ids=[
        "nothing",
        "garbage",
        "signed-by-another-key",
        "expired",
        "not-bearer",
        "fleet-token-as-bearer",
        "wrong-fleet-token",
        "jwt-in-the-fleet-header",
    ],
)
def test_everything_else_is_refused(path: str, headers: dict[str, str]) -> None:
    assert _client().get(path, headers=headers).status_code == 401


@pytest.mark.parametrize("path", PATHS)
def test_a_bad_bearer_is_not_rescued_by_a_good_fleet_token(path: str) -> None:
    """A presented credential is judged, never skipped in favour of another."""
    headers = {"Authorization": "Bearer not-a-jwt", "X-Network-Auth-Token": FLEET}

    assert _client().get(path, headers=headers).status_code == 401


@pytest.mark.parametrize("path", PATHS)
def test_no_verification_key_refuses_every_bearer(path: str) -> None:
    client = _client(public_key=None)

    assert client.get(path, headers={"Authorization": f"Bearer {_token()}"}).status_code == 401
