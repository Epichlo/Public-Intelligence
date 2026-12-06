"""A model no node advertises is a 404 `model_not_found`; an outage is a 503.

Decision D16. The `openai` SDK retries a 5xx and not a 404, so answering a mistyped
model name with 503 cost three round trips and pointed the developer at the
network. See specs/unknown-model-is-404.md.
"""

from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import test_graceful_degradation as degradation

_app = degradation._app
_complete = degradation._complete
key_pair = degradation.key_pair
auth = degradation.auth

UNKNOWN = "a-model-nobody-hosts"


def _without_engine(client: TestClient) -> TestClient:
    """The registry-scan path the gateway falls back to when no engine is wired."""
    cast(FastAPI, client.app).state.scheduling_engine = None
    return client


@pytest.mark.parametrize("engine", [True, False], ids=["engine", "registry-scan"])
@pytest.mark.parametrize("stream", [False, True], ids=["whole", "streamed"])
def test_a_model_no_registered_node_lists_is_404_model_not_found(
    key_pair: tuple[rsa.RSAPrivateKey, str], auth: dict[str, str], engine: bool, stream: bool
) -> None:
    client = _app(key_pair) if engine else _without_engine(_app(key_pair))

    response = _complete(client, auth, model=UNKNOWN, stream=stream)

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "model_not_found"
    assert error["param"] == "model"
    assert error["type"] == "invalid_request_error"
    assert UNKNOWN in error["message"]
    assert response.json()["detail"] == error["message"]
    assert "llama3" not in response.text, "the refusal must not name a substitute"


@pytest.mark.parametrize("engine", [True, False], ids=["engine", "registry-scan"])
def test_an_empty_fleet_is_503_whatever_the_model(
    key_pair: tuple[rsa.RSAPrivateKey, str], auth: dict[str, str], engine: bool
) -> None:
    """Every name is unknown then; the fact worth reporting is the outage."""
    client = _app(key_pair, with_node=False)
    if not engine:
        _without_engine(client)

    response = _complete(client, auth, model=UNKNOWN)

    assert response.status_code == 503
    assert response.json()["error"]["type"] == "server_error"
    assert response.json()["error"]["code"] is None


def test_a_model_that_is_listed_but_cannot_be_served_now_is_503(
    key_pair: tuple[rsa.RSAPrivateKey, str], auth: dict[str, str]
) -> None:
    """The node lists it and the matchmaker still found nobody: retrying is reasonable."""
    client = _app(key_pair)

    with patch.object(
        cast(FastAPI, client.app).state.scheduling_engine,
        "schedule_task",
        new=AsyncMock(side_effect=ValueError("No active nodes satisfy the task requirements.")),
    ):
        response = _complete(client, auth, model="llama3")

    assert response.status_code == 503
    assert response.json()["error"]["code"] is None
