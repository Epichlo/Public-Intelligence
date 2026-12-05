"""A node's advertised model names are names, bounded in length and number (M-8fe4c55d6c).

Every name a node advertises goes into the `GET /v1/models` catalogue every requester
reads, and into matchmaking. Neither registration nor `PUT /nodes/{id}/models` bounded
them: a node could advertise a megabyte-long name, one with a newline or a control
character, or a hundred thousand of them. Real Ollama names are short printable ASCII
with no whitespace (`llama3:8b-instruct-q4_0`, `hf.co/user/repo:Q4_K_M`).
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from scheduler.models.node import MAX_ADVERTISED_MODELS, ModelCatalogueUpdate
from tests.api.test_model_catalogue_update import register
from tests.factories import OPERATOR, make_node

REAL_NAMES = [
    "llama3",
    "llama3:8b-instruct-q4_0",
    "library/mistral:latest",
    "hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF:Q4_K_M",
    "registry.example:5000/team/model@sha256:" + "a" * 64,
    "x" * 256,
]
BAD_NAMES = ["", "x" * 257, "two words", "line\nbreak", "tab\tname", "nul\x00", "bell\x07", "café"]


@pytest.mark.parametrize("name", REAL_NAMES)
def test_real_ollama_names_are_accepted(name: str) -> None:
    assert make_node(models=[name]).available_models == [name]
    assert ModelCatalogueUpdate(available_models=[name]).available_models == [name]


@pytest.mark.parametrize("name", BAD_NAMES)
def test_a_name_that_is_not_a_model_name_is_refused(name: str) -> None:
    with pytest.raises(ValidationError):
        make_node(models=[name])
    with pytest.raises(ValidationError):
        ModelCatalogueUpdate(available_models=[name])


def test_the_number_of_names_is_bounded() -> None:
    at_cap = [f"m{i}" for i in range(MAX_ADVERTISED_MODELS)]
    assert len(make_node(models=at_cap).available_models) == MAX_ADVERTISED_MODELS
    with pytest.raises(ValidationError):
        make_node(models=[*at_cap, "one-more"])
    with pytest.raises(ValidationError):
        ModelCatalogueUpdate(available_models=[*at_cap, "one-more"])


@pytest.mark.anyio
async def test_a_bad_catalogue_push_is_422_and_changes_nothing(client: AsyncClient) -> None:
    await register(client, make_node("n1", models=["llama3"]))

    response = await client.put("/nodes/n1/models", json={"available_models": ["a\nb"]})
    assert response.status_code == 422, response.text

    listed = await client.get("/nodes/n1", headers=OPERATOR)
    assert listed.json()["available_models"] == ["llama3"]


@pytest.mark.anyio
async def test_a_registration_with_a_bad_name_is_422(client: AsyncClient) -> None:
    body: dict[str, Any] = make_node("n2").model_dump(mode="json")
    body["available_models"] = ["x" * 10_000]
    response = await client.post("/nodes/register", json=body)
    assert response.status_code == 422, response.text
