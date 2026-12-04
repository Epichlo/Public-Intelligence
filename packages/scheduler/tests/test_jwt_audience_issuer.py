"""A gateway token must be one the Scheduler issued, for the gateway.

jwt.decode checked the signature and, only when present, exp -- not audience or
issuer. Any RS256 token signed with a configured key was accepted, whatever service
it was minted for (audit finding M-508fa74716). exp was already required.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from scheduler.api.ingress import JWT_AUDIENCE, JWT_ISSUER
from scheduler.main import create_app

PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUBLIC_PEM = (
    PRIVATE.public_key()
    .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    .decode()
)
UNSET = object()


def token(aud: Any = JWT_AUDIENCE, iss: Any = JWT_ISSUER, exp: Any = "default") -> str:
    claims: dict[str, Any] = {"sub": "u", "tenant_id": "tenant-a", "iat": datetime.now(UTC)}
    if aud is not UNSET:
        claims["aud"] = aud
    if iss is not UNSET:
        claims["iss"] = iss
    if exp == "default":
        claims["exp"] = datetime.now(UTC) + timedelta(minutes=10)
    return jwt.encode(claims, PRIVATE, algorithm="RS256")


def status_for(tok: str) -> int:
    app = create_app()
    app.state.jwt_public_key = PUBLIC_PEM
    code: int = (
        TestClient(app)
        .post(
            "/v1/chat/completions",
            json={"model": "llama3", "messages": [{"role": "user", "content": "hi"}]},
            headers={"Authorization": f"Bearer {tok}"},
        )
        .status_code
    )
    return code


def test_a_token_for_the_gateway_from_the_scheduler_gets_past_auth() -> None:
    assert status_for(token()) != 401


@pytest.mark.parametrize(
    "tok",
    [
        pytest.param(lambda: token(aud=UNSET), id="no-audience"),
        pytest.param(lambda: token(aud="some-other-service"), id="wrong-audience"),
        pytest.param(lambda: token(iss=UNSET), id="no-issuer"),
        pytest.param(lambda: token(iss="someone-else"), id="wrong-issuer"),
        pytest.param(lambda: token(exp=UNSET), id="no-expiry"),
        # The realistic case: a token minted with the same key for another service,
        # which names no audience and a foreign issuer.
        pytest.param(lambda: token(aud=UNSET, iss="someone-else"), id="other-service-token"),
    ],
)
def test_a_validly_signed_token_with_the_wrong_claims_is_refused(tok: Any) -> None:
    assert status_for(tok()) == 401
