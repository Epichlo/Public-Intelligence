"""Unit and integration tests for Node Phase 4.8 Async KV-Cache Checkpointing."""

from node.models.sharding import KVCacheSnapshot

from experimental.node.kv_cache import KVCacheManager


def test_node_kv_cache_manager_create_snapshot() -> None:
    """Verify Node KVCacheManager snapshot creation and checksum validation."""
    mgr = KVCacheManager(node_id="node-test-1")
    snapshot = mgr.create_snapshot(
        task_id="node-task-1",
        sequence_id=32,
        start_layer=1,
        end_layer=16,
        cache_data=b"node_kv_bytes_data",
    )

    assert isinstance(snapshot, KVCacheSnapshot)
    assert snapshot.node_id == "node-test-1"
    assert snapshot.sequence_id == 32
    snapshot.verify_checksum()

    stored = mgr.get_latest_snapshot("node-task-1")
    assert stored is not None
    assert stored.checksum == snapshot.checksum


def test_node_kv_cache_manager_clear_snapshots() -> None:
    """Verify purging of task snapshots upon task completion."""
    mgr = KVCacheManager(node_id="node-test-1")
    mgr.create_snapshot("node-task-purge", 16, 1, 8, b"data1")
    mgr.create_snapshot("node-task-purge", 32, 1, 8, b"data2")

    assert mgr.get_latest_snapshot("node-task-purge") is not None
    mgr.clear_task_snapshots("node-task-purge")
    assert mgr.get_latest_snapshot("node-task-purge") is None


def test_node_kv_cache_latest_is_the_highest_sequence_of_that_task() -> None:
    """The latest snapshot is the highest sequence_id, not the first or last stored.

    Stored out of order, with a higher sequence under another task, so `min`, the
    first insertion, the last insertion and an unfiltered `max` each pick a different
    snapshot than the right one.
    """
    mgr = KVCacheManager(node_id="node-test-1")
    mgr.create_snapshot("node-task-order", 32, 1, 8, b"middle")
    mgr.create_snapshot("node-task-order", 48, 1, 8, b"highest")
    mgr.create_snapshot("node-task-order", 16, 1, 8, b"lowest")
    mgr.create_snapshot("node-task-other", 96, 1, 8, b"other task")

    latest = mgr.get_latest_snapshot("node-task-order")
    assert latest is not None
    assert latest.task_id == "node-task-order"
    assert latest.sequence_id == 48
    assert latest.cache_bytes == b"highest"


def test_node_kv_cache_refuses_a_tampered_remote_snapshot() -> None:
    """A remote snapshot whose bytes no longer match its checksum is not stored."""
    source = KVCacheManager(node_id="node-peer")
    genuine = source.create_snapshot("node-task-remote", 8, 1, 8, b"genuine bytes")
    tampered = genuine.model_copy(update={"cache_bytes": b"forged bytes!"})

    mgr = KVCacheManager(node_id="node-test-1")
    assert mgr.store_remote_snapshot(tampered) is False
    assert mgr.get_latest_snapshot("node-task-remote") is None

    assert mgr.store_remote_snapshot(genuine) is True
    stored = mgr.get_latest_snapshot("node-task-remote")
    assert stored is not None
    assert stored.cache_bytes == b"genuine bytes"


def test_node_kv_cache_clear_leaves_other_tasks_alone() -> None:
    """Purging one task's snapshots must not purge another task's."""
    mgr = KVCacheManager(node_id="node-test-1")
    mgr.create_snapshot("node-task-done", 16, 1, 8, b"done")
    mgr.create_snapshot("node-task-live", 16, 1, 8, b"live")

    mgr.clear_task_snapshots("node-task-done")

    assert mgr.get_latest_snapshot("node-task-done") is None
    survivor = mgr.get_latest_snapshot("node-task-live")
    assert survivor is not None
    assert survivor.cache_bytes == b"live"
