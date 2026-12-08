"""The website's playground issuance request works against the real Scheduler (D17).

The dashboard's server asks `POST /v1/credentials` for the playground's token with
the JSON body in `packages/website/src/lib/playground-credential-request.json`. The
website's own tests mock the Scheduler, so nothing there would notice the body
being refused, or a token that the gateway rejects. This posts that exact file to
the Scheduler's real app and spends what comes back.
"""

from __future__ import annotations

import json
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER
from scheduler.core.config import Settings, get_settings
from scheduler.main import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent
REQUEST = REPO_ROOT / "packages" / "website" / "src" / "lib" / "playground-credential-request.json"
FLEET, OPERATOR = "fleet-token", "operator-token"


@pytest.fixture
def scheduler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, str]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_path = tmp_path / "jwt_private.pem"
    key_path.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    public = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    app = create_app(jwt_public_key=public)
    settings = Settings(
        network_auth_token=FLEET,
        operator_token=OPERATOR,
        jwt_private_key_path=str(key_path),
        # The Scheduler's ceiling, not the request, is what could make this long:
        # a generous ceiling proves the one-hour lifetime comes from the website.
        credential_max_ttl_hours=8760,
    )
    app.dependency_overrides[get_settings] = lambda: settings
    monkeypatch.setattr("scheduler.api.credentials.get_settings", lambda: settings)
    return TestClient(app), public


def test_the_websites_request_yields_a_short_lived_playground_token(
    scheduler: tuple[TestClient, str],
) -> None:
    client, public = scheduler
    body = json.loads(REQUEST.read_text(encoding="utf-8"))

    issued = client.post(
        "/v1/credentials",
        json=body,
        headers={"X-Network-Auth-Token": FLEET, "X-Operator-Token": OPERATOR},
    )

    assert issued.status_code == 201, issued.text
    token = issued.json()["token"]
    claims = jwt.decode(
        token, public, algorithms=["RS256"], audience=JWT_AUDIENCE, issuer=JWT_ISSUER
    )
    assert claims["tenant_id"] == "playground"
    assert int(claims["exp"]) - int(claims["iat"]) <= 3600

    spent = client.get("/v1/models", headers={"Authorization": f"Bearer {token}"})
    assert spent.status_code == 200, spent.text


def test_the_same_request_without_the_operator_token_is_refused(
    scheduler: tuple[TestClient, str],
) -> None:
    """A host's dashboard holds the fleet token only (D10); it must get nothing."""
    client, _ = scheduler
    body = json.loads(REQUEST.read_text(encoding="utf-8"))

    refused = client.post("/v1/credentials", json=body, headers={"X-Network-Auth-Token": FLEET})

    assert refused.status_code == 403
    assert "token" not in refused.json()
