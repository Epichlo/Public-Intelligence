"""A node must not subscribe to an unauthenticated wildcard tensor topic.

Found while doing ROADMAP C2. `Runtime.start()` called
`_setup_split_stage_listener()` on every node that got a Zenoh session, which
declared a subscriber on `public-intelligence/net/tasks/*/tensors/*` -- a wildcard,
with **no authentication of any kind** -- and on any matching sample:

  * deserialised attacker-controlled bytes via `TensorPayload.from_framed_bytes`,
  * if the payload began `shm://`, called
    `SharedMemoryIPC.read_data(<attacker-supplied name>)` and then `cleanup()`,
    which is an arbitrary shared-memory **read and unlink** on the host,
  * ran the inference backend,
  * and published a reply back onto the mesh.

ROADMAP 2.7 closed the unauthenticated mesh ingress paths by AES-256-GCM enveloping
every message that **changes registry state**. This one changes no registry state,
so it fell outside that scope and survived -- an authenticated telemetry path and an
authenticated inference path sitting next to a completely open one.

It exists to serve split inference, which is cut from v1 and answers 501 at the
gateway (ROADMAP N1). So the fix is removal, not authentication: there is nothing
for an authenticated version of this listener to do.

These tests assert on what the node declares on the wire, not on which function is
present, so re-adding the behaviour under another name still fails.
"""

from typing import Any

import pytest

from node.core.configuration import Settings
from node.runtime import Runtime


class _RecordingSession:
    """Records every subscriber a node declares."""

    def __init__(self) -> None:
        self.subscriptions: list[str] = []

    def declare_subscriber(self, key: str, handler: Any, **kwargs: Any) -> object:
        self.subscriptions.append(key)
        return type("Sub", (), {"undeclare": lambda self: None})()

    def declare_publisher(self, key: str, **kwargs: Any) -> object:
        return type(
            "Pub", (), {"put": lambda self, *a, **k: None, "undeclare": lambda self: None}
        )()

    def declare_queryable(self, key: str, handler: Any, **kwargs: Any) -> object:
        self.subscriptions.append(key)
        return type("Q", (), {"undeclare": lambda self: None})()

    def put(self, key: str, payload: Any, **kwargs: Any) -> None:
        pass


def test_runtime_has_no_split_stage_listener_at_all() -> None:
    """The method is gone, not merely unreferenced.

    Kept as a separate, blunt assertion from the wire-level one below: leaving the
    method behind and unwired is how ROADMAP N1's fabricating code path survived
    for weeks, and the lesson recorded there was to delete rather than to guard.
    """
    assert not hasattr(Runtime, "_setup_split_stage_listener"), (
        "the split-stage listener is back. It is an unauthenticated wildcard "
        "subscriber that reads host shared memory by attacker-supplied name, for a "
        "feature that is cut from v1."
    )


@pytest.mark.anyio
async def test_a_node_declares_no_wildcard_tensor_subscription(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing the node declares on start() may match the tensor activation topic.

    This drives the REAL start() with a recording mesh session. The previous version
    only touched the session if the removed method still existed, so it recorded
    nothing and passed vacuously -- a listener re-added under another name would have
    gone unseen (audit finding M-a92878e252). It also requires that something WAS
    declared, so it cannot pass by observing nothing again.
    """
    from unittest.mock import AsyncMock

    from node.clients.scheduler import SchedulerError

    session = _RecordingSession()
    scheduler = AsyncMock()
    scheduler.register.side_effect = SchedulerError("scheduler down for this test")
    ollama = AsyncMock()
    ollama.list_models.return_value = []
    runtime = Runtime(
        Settings(node_id="n1", network_auth_token="t" * 64),
        scheduler_client=scheduler,
        ollama_client=ollama,
    )
    monkeypatch.setattr(
        runtime.zenoh_client, "start", lambda: setattr(runtime.zenoh_client, "session", session)
    )
    await runtime.start()
    try:
        assert session.subscriptions, "start() declared nothing; this test is observing nothing"
        forbidden = [key for key in session.subscriptions if "tensors" in key]
        assert not forbidden, f"node subscribed to unauthenticated tensor topics: {forbidden}"
    finally:
        await runtime.stop()


def test_the_runtime_no_longer_imports_the_split_transport() -> None:
    """`node.core.transport` must not be reachable from the live runtime module.

    `transport.py` is split-inference plumbing (ROADMAP C2). After this change its
    only remaining importer was the listener above, so the import going away is what
    makes the module genuinely unreferenced by shipping code rather than merely
    unused-looking.
    """
    source = (Runtime.__module__, "node.runtime")
    assert source[0] == source[1]

    import inspect

    text = inspect.getsource(__import__("node.runtime", fromlist=["x"]))
    found = _transport_imports(text)
    assert not found, (
        f"node/runtime.py imports the split transport again ({found}) -- that module "
        "is cut from v1 and its last live caller was the unauthenticated tensor listener."
    )


def _transport_imports(source: str) -> list[str]:
    """Every way `source` names a `transport` module: import forms and dynamic loads.

    A substring check for "core.transport" missed `from node.core import transport`,
    `from .core import transport` and `importlib.import_module(...)` (M-8627d39ec9).
    """
    import ast

    hits: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            hits += [a.name for a in node.names if a.name.split(".")[-1] == "transport"]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.split(".")[-1] == "transport":
                hits.append(f"from {'.' * node.level}{module}")
            hits += [
                f"from {'.' * node.level}{module} import {a.name}"
                for a in node.names
                if a.name == "transport"
            ]
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and "." in node.value
            and node.value.split(".")[-1] == "transport"
        ):
            hits.append(repr(node.value))
    return hits


@pytest.mark.parametrize(
    "line",
    [
        "import node.core.transport",
        "from node.core import transport",
        "from .core import transport",
        "from node.core.transport import BackpressuredStreamRouter",
        "import importlib\nmod = importlib.import_module('node.core.transport')",
        "def lazy():\n    from node.core import transport\n    return transport",
    ],
)
def test_the_import_check_sees_every_import_form(line: str) -> None:
    assert _transport_imports(line), line


def test_the_import_check_ignores_unrelated_names() -> None:
    assert not _transport_imports("import asyncio\nfrom node.core import runtime\nx = 'transport'")
