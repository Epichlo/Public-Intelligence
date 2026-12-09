"""A Zenoh session that cannot close must not stop the Scheduler shutting down.

Found by scripts/verify_nat.py (D24). With a node behind a NAT, the router was
still dialling the node's unreachable peer locators when the Scheduler stopped, so
`session.close()` raised `zenoh.ZError: close operation timed out!`. That escaped
`ZenohRouter.stop()` and the lifespan, uvicorn reported "Application shutdown
failed. Exiting.", and the steps after it never ran -- the SQLite store was never
closed and `scheduler_stopped` was never logged.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import zenoh

from scheduler.core.zenoh_router import ZenohRouter
from scheduler.main import create_app, lifespan
from scheduler.persistence.sqlite_store import SQLiteStore
from scheduler.registry.node_registry import NodeRegistry


class _StuckSession:
    """A session whose close times out, as zenoh's does with a dial still pending."""

    def __init__(self) -> None:
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        raise zenoh.ZError("close operation timed out!")


class _Recorder:
    """Stands in for the module's logger and keeps every call.

    Not `structlog.testing.capture_logs`: that reconfigures structlog, and once any
    earlier test has run the lifespan (`cache_logger_on_first_use=True`) the
    module-level logger is cached against the old configuration and the capture
    sees nothing. The gate's second interpreter ran the files in an order where
    that happened, and this test failed there while passing alone.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def __getattr__(self, level: str) -> Any:
        def record(event: str, *args: Any, **fields: Any) -> None:
            self.calls.append((level, event, fields))

        return record


def _router() -> ZenohRouter:
    config = zenoh.Config()
    config.insert_json5("scouting/multicast/enabled", "false")
    return ZenohRouter(NodeRegistry(), config=config)


def test_stop_reports_a_close_that_times_out_and_does_not_raise() -> None:
    router = _router()
    stuck = _StuckSession()
    router.session = stuck  # type: ignore[assignment]
    recorder = _Recorder()
    with patch("scheduler.core.zenoh_router.logger", recorder):
        router.stop()
    assert stuck.close_calls == 1
    assert router.session is None
    failed = [c for c in recorder.calls if c[1] == "zenoh_router_close_failed"]
    assert failed and "timed out" in failed[0][2]["error"]
    assert failed[0][0] == "warning"


def test_stop_does_not_swallow_a_bug() -> None:
    """Only zenoh's own error is survivable; a programming error still surfaces."""

    class _Broken:
        def close(self) -> None:
            raise AttributeError("not a zenoh failure")

    router = _router()
    router.session = _Broken()  # type: ignore[assignment]
    with pytest.raises(AttributeError):
        router.stop()


@pytest.mark.anyio
async def test_the_store_is_closed_even_when_the_mesh_will_not_close(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "state.db")
    closed: list[bool] = []
    real_close = store.close

    async def spy_close() -> None:
        closed.append(True)
        await real_close()

    def fake_start(self: ZenohRouter) -> None:
        self.session = _StuckSession()  # type: ignore[assignment]

    app = create_app(store=store)
    with (
        patch.object(store, "close", spy_close),
        patch.object(ZenohRouter, "start", fake_start),
    ):
        # The lifespan configures logging itself, so its log lines are not captured
        # here; leaving the block without an exception and the store closed is the
        # evidence. Before the fix the ZError escaped this `async with`.
        async with lifespan(app):
            pass
    assert closed == [True], "the store was not closed"
