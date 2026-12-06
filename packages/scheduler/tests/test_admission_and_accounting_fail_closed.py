"""Registration, signing-key loading, metering and persistence fail closed.

- M-368a9ea45a: registration read `app.state.invites` with a None default, so an
  app wired without the invite registry skipped admission entirely.
- M-bd1fbeb555: a failed credential save after a successful `register` left the
  node registered with no credential, while `finally` refunded the invite as if
  admission had failed.
- M-e178e1afbd: an encrypted signing key raised TypeError past the
  (OSError, ValueError) handler, a bare 500 instead of the documented 503.
- M-0b66da0519: the usage record and the host credit shared one try, so a failing
  usage write skipped the credit for work that was done.
- M-ac39ca532f: a write that failed part-way left its open transaction on the
  shared connection, and the next write's commit made the half-write permanent.
- M-d603af9456: a skipped invite row was logged with no code_hash and no cause.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from scheduler.api import credentials as credentials_module
from scheduler.api import openai as openai_module
from scheduler.api.ingress import KID_PRIMARY
from scheduler.core.config import Settings, get_settings
from scheduler.core.invites import hash_code
from scheduler.main import create_app
from scheduler.models.node import GPUInfo, Node
from scheduler.persistence.sqlite_store import SQLiteStore
from tests.responses import HTTPResponse

TOKEN = "fleet-token"


def _node(node_id: str = "node-1") -> Node:
    return Node(
        node_id=node_id,
        hostname="h",
        ip_address="10.0.0.1",
        region="us-east",
        gpu=GPUInfo(name="RTX 4090", vram_total_gb=24.0, vram_available_gb=20.0),
        cpu_cores=8,
        ram_total_gb=32.0,
        available_models=["llama3"],
    )


def _client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(network_auth_token=TOKEN)
    return TestClient(app, raise_server_exceptions=False)


def _register(client: TestClient, code: str | None = None) -> HTTPResponse:
    headers = {"X-Network-Auth-Token": TOKEN, "X-Node-Credential": "own-credential"}
    if code is not None:
        headers["X-Invite-Code"] = code
    return client.post("/nodes/register", json=_node().model_dump(mode="json"), headers=headers)


def test_registration_without_an_invite_registry_is_refused() -> None:
    client = _client()
    del cast(FastAPI, client.app).state.invites
    response = _register(client)
    assert response.status_code == 503, response.text
    assert asyncio.run(cast(FastAPI, client.app).state.registry.get("node-1")) is None


def test_a_failed_credential_save_undoes_the_registration() -> None:
    client = _client()
    code, _ = asyncio.run(cast(FastAPI, client.app).state.invites.issue(label="t"))
    registry = cast(FastAPI, client.app).state.registry
    registry.set_node_token = AsyncMock(side_effect=OSError("database is locked"))

    response = _register(client, code)

    assert response.status_code == 500
    assert asyncio.run(registry.get("node-1")) is None, "registered with no credential"
    fresh = cast(FastAPI, client.app).state.invites._invites[hash_code(code)]
    assert fresh.uses == 0, "the refund and the registry disagree"


def test_a_failed_rollback_is_logged_and_the_save_error_still_surfaces() -> None:
    # If undoing the registration also fails, the node is left registered with no
    # credential. That must be visible in the log, and the original failure must
    # still be what the caller sees.
    client = _client()
    code, _ = asyncio.run(cast(FastAPI, client.app).state.invites.issue(label="t"))
    registry = cast(FastAPI, client.app).state.registry
    registry.set_node_token = AsyncMock(side_effect=OSError("database is locked"))
    registry.unregister = AsyncMock(side_effect=OSError("still locked"))

    with capture_logs() as logs:
        response = _register(client, code)

    assert response.status_code == 500
    rollback = [e for e in logs if e["event"] == "registration_rollback_failed"]
    assert rollback, f"rollback failure not logged: {[e['event'] for e in logs]}"
    assert rollback[0]["node_id"] == "node-1"


def test_an_encrypted_signing_key_is_a_503_not_a_crash(tmp_path: Path) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(b"passphrase"),
    )
    path = tmp_path / "jwt_private_key.pem"
    path.write_bytes(pem)

    settings = Settings(jwt_private_key_path=str(path))
    with pytest.raises(HTTPException) as caught:
        credentials_module._signing_key(KID_PRIMARY, settings)
    assert caught.value.status_code == 503


def test_a_key_type_the_backend_cannot_load_is_a_503_not_a_crash(tmp_path: Path) -> None:
    # UnsupportedAlgorithm is not a ValueError/TypeError/OSError, so only its own
    # entry in the except tuple keeps it from escaping as a bare 500.
    path = tmp_path / "jwt_private_key.pem"
    path.write_bytes(b"-----BEGIN PRIVATE KEY-----\n-----END PRIVATE KEY-----\n")
    settings = Settings(jwt_private_key_path=str(path))
    refused = UnsupportedAlgorithm("key type not supported by this backend")
    with (
        patch("scheduler.api.credentials.serialization.load_pem_private_key", side_effect=refused),
        pytest.raises(HTTPException) as caught,
    ):
        credentials_module._signing_key(KID_PRIMARY, settings)
    assert caught.value.status_code == 503


def test_a_failed_usage_write_still_credits_the_host() -> None:
    meter = MagicMock()
    meter.record = AsyncMock(side_effect=OSError("disk full"))
    ledger = MagicMock()
    ledger.record_host_contribution = AsyncMock()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(usage_meter=meter, ledger=ledger))
    )

    asyncio.run(
        openai_module._meter(
            request,  # type: ignore[arg-type]
            request_id="r",
            tenant_id="t",
            node=_node(),
            model="llama3",
            prompt_tokens=1,
            completion_tokens=1,
            started_at=time.perf_counter(),
        )
    )
    ledger.record_host_contribution.assert_awaited_once()


class _FailingConnection:
    """The real connection, except one statement raises, as a locked database does."""

    def __init__(self, real: sqlite3.Connection, fail_on: str) -> None:
        self._real = real
        self.fail_on = fail_on

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
        if self.fail_on and self.fail_on in sql:
            raise sqlite3.OperationalError("database is locked")
        return self._real.execute(sql, *args)

    def commit(self) -> None:
        self._real.commit()

    def __enter__(self) -> _FailingConnection:
        self._real.__enter__()
        return self

    def __exit__(self, *exc: Any) -> bool:
        return self._real.__exit__(*exc)


def test_a_half_failed_write_is_rolled_back_not_committed_later(tmp_path: Path) -> None:
    path = tmp_path / "s.db"
    store = SQLiteStore(path)
    asyncio.run(store.save_node(_node("keep-me")))
    store._connection = _FailingConnection(store._conn, "DELETE FROM node_tokens")  # type: ignore[assignment]

    with pytest.raises(sqlite3.OperationalError):
        asyncio.run(store.delete_node("keep-me"))
    store._connection.fail_on = ""  # type: ignore[union-attr]
    asyncio.run(store.save_node_token("other", "tok"))  # the next write commits

    reopened = SQLiteStore(path)
    assert [n.node_id for n in asyncio.run(reopened.load_nodes())] == ["keep-me"]


def test_a_skipped_invite_row_names_its_hash_and_cause(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = SQLiteStore(tmp_path / "s.db")
    store._conn.execute(
        "INSERT INTO invites (code_hash, label, max_uses, uses, revoked, created_at) "
        "VALUES ('abc123', '', 0, 0, 0, 0.0)"
    )
    store._conn.commit()

    with caplog.at_level(logging.ERROR):
        assert asyncio.run(store.load_invites()) == []

    record = next(r for r in caplog.records if "invite" in r.getMessage())
    assert "abc123" in record.getMessage()
    assert record.exc_info is not None
