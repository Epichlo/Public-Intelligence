"""Gateway errors carry `error.message`, where OpenAI clients look.

They carried only FastAPI's `detail`. See specs/openai-shaped-errors.md.
"""

import pytest
from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient

from scheduler.core.config import Settings, get_settings
from scheduler.main import create_app

FLEET = "fleet-token-for-tests"


@pytest.fixture
def client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(network_auth_token=FLEET)
    probe = APIRouter()

    @probe.get("/v1/models/_probe/{status}")
    async def raise_status(status: int) -> None:
        raise HTTPException(
            status_code=status, detail=f"probe {status}", headers={"Retry-After": "7"}
        )

    @probe.get("/v1/models/_probe/structured/detail")
    async def raise_structured() -> None:
        raise HTTPException(status_code=409, detail={"reason": "structured"})

    app.include_router(probe)
    return TestClient(app)


def test_a_refused_chat_request_has_an_openai_error(client: TestClient) -> None:
    response = client.post("/v1/chat/completions", json={"model": "m", "messages": []})

    assert response.status_code == 401
    body = response.json()
    assert body["error"]["message"] == body["detail"]
    assert body["error"]["type"] == "authentication_error"
    assert set(body["error"]) == {"message", "type", "code", "param"}


def test_a_missing_model_has_an_openai_error(client: TestClient) -> None:
    response = client.get("/v1/models/nope", headers={"X-Network-Auth-Token": FLEET})

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["message"] == "Model 'nope' not found among active nodes."
    assert body["error"]["type"] == "invalid_request_error"
    assert body["detail"] == body["error"]["message"]


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, "invalid_request_error"),
        (401, "authentication_error"),
        (403, "authentication_error"),
        (404, "invalid_request_error"),
        (429, "rate_limit_error"),
        (500, "server_error"),
        (502, "server_error"),
        (503, "server_error"),
    ],
)
def test_the_type_follows_the_status_and_the_status_is_unchanged(
    client: TestClient, status: int, kind: str
) -> None:
    response = client.get(f"/v1/models/_probe/{status}")

    assert response.status_code == status
    assert response.json()["error"]["type"] == kind
    assert response.json()["error"]["message"] == f"probe {status}"
    assert response.json()["detail"] == f"probe {status}"


def test_headers_the_route_set_survive(client: TestClient) -> None:
    assert client.get("/v1/models/_probe/429").headers["Retry-After"] == "7"


def test_a_structured_detail_is_kept_and_summarised_without_adding_to_it(
    client: TestClient,
) -> None:
    body = client.get("/v1/models/_probe/structured/detail").json()

    assert body["detail"] == {"reason": "structured"}
    assert body["error"]["message"] == '{"reason": "structured"}'


def test_a_validation_failure_names_the_field(client: TestClient) -> None:
    response = client.get("/v1/models/_probe/not-a-number")

    assert response.status_code == 422
    body = response.json()
    assert isinstance(body["detail"], list)
    assert body["error"]["type"] == "invalid_request_error"
    assert body["error"]["param"] == "status"
    assert "status" in body["error"]["message"]


@pytest.mark.parametrize(
    "path", ["/nodes", "/usage", "/nodes/x/contribution", "/v1/batch/batch_000000000000"]
)
def test_routes_outside_the_chat_and_model_surface_answer_as_before(
    client: TestClient, path: str
) -> None:
    """`/v1/batch` included: its refusals are pinned to carry `detail` alone."""
    response = client.get(path)

    assert response.status_code == 401
    assert set(response.json()) == {"detail"}
