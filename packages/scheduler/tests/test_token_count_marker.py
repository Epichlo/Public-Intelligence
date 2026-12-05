"""Each database says from when its token counts are exact.

A Scheduler older than `dbce566` overstated `completion_tokens` for completions
streamed over the mesh, and those rows are not corrected
(specs/past-streamed-token-counts.md). The database now records when a Scheduler
that counts correctly first opened it, and the usage reads say how many of the
requests they cover are older than that. See specs/token-count-marker.md.
"""

import sqlite3
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from scheduler.core.config import Settings, get_settings
from scheduler.core.metering import UsageRecord
from scheduler.main import create_app
from scheduler.models.node import GPUInfo, Node
from scheduler.persistence import SQLiteStore

FLEET = "fleet-token-for-tests"
OPERATOR = "operator-token-for-tests"
CREDENTIAL = "credential-of-node-1"
OPERATOR_HEADERS = {"X-Network-Auth-Token": FLEET, "X-Operator-Token": OPERATOR}

LONG_AGO = 1_700_000_000.0


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "scheduler.db"


def _record(request_id: str, recorded_at: float, completion_tokens: int = 11) -> UsageRecord:
    return UsageRecord(
        request_id=request_id,
        tenant_id="tenant-a",
        node_id="node-1",
        model="llama3",
        prompt_tokens=7,
        completion_tokens=completion_tokens,
        duration_seconds=1.5,
        recorded_at=recorded_at,
    )


async def _database_from_an_older_scheduler(db: Path) -> None:
    """Two usage rows and no marker: what a Scheduler without this change left."""
    store = SQLiteStore(db)
    await store.save_usage(_record("old-1", LONG_AGO, completion_tokens=900))
    await store.save_usage(_record("old-2", LONG_AGO + 60, completion_tokens=11))
    await store.close()
    raw = sqlite3.connect(db)
    raw.execute("DELETE FROM schema_meta WHERE key = 'token_counts_exact_from'")
    raw.commit()
    raw.close()


def _rows(db: Path) -> list[tuple[object, ...]]:
    raw = sqlite3.connect(db)
    try:
        return raw.execute("SELECT * FROM usage_records ORDER BY id").fetchall()
    finally:
        raw.close()


async def test_a_new_database_is_marked_when_it_is_first_opened(db: Path) -> None:
    before = time.time()
    store = SQLiteStore(db)

    marker = await store.token_counts_exact_from()

    assert marker is not None
    assert before <= marker <= time.time()
    await store.close()
    raw = sqlite3.connect(db)
    stored = raw.execute(
        "SELECT value FROM schema_meta WHERE key = 'token_counts_exact_from'"
    ).fetchone()
    raw.close()
    assert stored is not None and float(stored[0]) == marker


async def test_the_marker_is_written_once(db: Path) -> None:
    first = SQLiteStore(db)
    marker = await first.token_counts_exact_from()
    await first.close()

    with patch("time.time", return_value=(marker or 0) + 86_400):
        second = SQLiteStore(db)
        again = await second.token_counts_exact_from()
        await second.close()

    assert again == marker, "re-opening the database moved the marker"


async def test_an_older_database_is_marked_after_the_rows_it_already_holds(db: Path) -> None:
    await _database_from_an_older_scheduler(db)
    rows_before = _rows(db)

    store = SQLiteStore(db)
    marker = await store.token_counts_exact_from()
    await store.close()

    assert marker is not None and marker > LONG_AGO + 60
    assert _rows(db) == rows_before, "marking the database changed a usage row"


def _client(db: Path) -> TestClient:
    app = create_app(store=SQLiteStore(db))
    app.dependency_overrides[get_settings] = lambda: Settings(
        network_auth_token=FLEET, operator_token=OPERATOR
    )
    return TestClient(app)


async def test_every_usage_read_says_how_many_requests_predate_the_marker(db: Path) -> None:
    await _database_from_an_older_scheduler(db)
    rows_before = _rows(db)

    with patch("scheduler.main.ZenohRouter"), _client(db) as client:
        await client.app.state.usage_meter.record(_record("new-1", time.time() + 1))  # type: ignore[attr-defined]
        node_1 = Node(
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
            "/nodes/register",
            json=node_1.model_dump(),
            headers={"X-Network-Auth-Token": FLEET, "X-Node-Credential": CREDENTIAL},
        )
        assert registered.status_code == 201, registered.text

        fleet = client.get("/usage", headers=OPERATOR_HEADERS).json()
        node = client.get("/nodes/node-1/usage", headers=OPERATOR_HEADERS).json()
        own = client.get(
            "/nodes/node-1/contribution",
            headers={"X-Network-Auth-Token": FLEET, "X-Node-Credential": CREDENTIAL},
        ).json()
        metrics = client.get("/metrics", headers=OPERATOR_HEADERS).json()

    marker = fleet["token_counts_exact_from"]
    assert isinstance(marker, float) and marker > LONG_AGO + 60
    for body in (fleet, node, own, metrics):
        assert body["token_counts_exact_from"] == marker
        assert body["requests_before_exact_token_counts"] == 2, body
    assert _rows(db)[:2] == rows_before, "a read changed a stored usage row"


async def test_a_new_database_never_labels_anything(db: Path) -> None:
    with patch("scheduler.main.ZenohRouter"), _client(db) as client:
        await client.app.state.usage_meter.record(_record("new-1", time.time()))  # type: ignore[attr-defined]
        fleet = client.get("/usage", headers=OPERATOR_HEADERS).json()

    assert fleet["token_counts_exact_from"] is not None
    assert fleet["requests_before_exact_token_counts"] == 0


def test_without_a_database_there_is_no_marker_and_nothing_is_labelled() -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        network_auth_token=FLEET, operator_token=OPERATOR
    )

    fleet = TestClient(app).get("/usage", headers=OPERATOR_HEADERS).json()

    assert fleet["token_counts_exact_from"] is None
    assert fleet["requests_before_exact_token_counts"] == 0
