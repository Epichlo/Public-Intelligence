"""Defaults that dial strangers, empty a catalogue, or key on nothing are gone.

- M-938792fed4: the Scheduler's default Zenoh bootstrap router was
  `tcp/bootstrap.public-intelligence.net:7447`. D6 decided no network is operated
  and no domain registered, so by default every Scheduler dialled a name anyone
  could register. The node's twin default was emptied earlier; this one was missed.
- M-6341178050: `PUT /nodes/{id}/models` defaulted `available_models` to [], so a
  body that omitted or misspelled the field unadvertised every model the node had.
- M-1266acd4e7: `derive_key` accepted an empty token, so a sealed envelope could be
  keyed on nothing at all. Both callers already guard; the primitive now refuses
  too, as `mesh_protocol` does.
"""

from __future__ import annotations

import pytest
from pi_shared.mesh_auth import PURPOSE_TELEMETRY, MeshAuthError, derive_key, open_envelope, seal
from pydantic import ValidationError

from scheduler.core.config import Settings
from scheduler.models.node import ModelCatalogueUpdate


def test_the_scheduler_dials_no_bootstrap_router_by_default() -> None:
    assert Settings().bootstrap_routers == []


def test_a_catalogue_update_must_name_its_models() -> None:
    with pytest.raises(ValidationError):
        ModelCatalogueUpdate.model_validate({"available_model": ["llama3"]})
    assert ModelCatalogueUpdate.model_validate({"available_models": []}).available_models == []


@pytest.mark.parametrize("token", ["", None])
def test_no_key_is_derived_from_no_token(token: str | None) -> None:
    with pytest.raises(MeshAuthError):
        derive_key(token, PURPOSE_TELEMETRY)  # type: ignore[arg-type]
    with pytest.raises(MeshAuthError):
        seal({"x": 1}, node_id="n", token=token, purpose=PURPOSE_TELEMETRY)  # type: ignore[arg-type]
    sealed = seal({"x": 1}, node_id="n", token="real", purpose=PURPOSE_TELEMETRY)
    with pytest.raises(MeshAuthError):
        open_envelope(sealed, node_id="n", token=token, purpose=PURPOSE_TELEMETRY)  # type: ignore[arg-type]
