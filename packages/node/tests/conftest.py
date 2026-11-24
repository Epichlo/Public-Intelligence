"""Shared pytest fixtures for the Node test suite."""

from collections.abc import Iterator

import pytest

from node.api.auth import verify_node_auth
from node.core.completion_cache import CompletionCache
from node.main import app


def pytest_configure(config: pytest.Config) -> None:
    """Register custom markers."""
    config.addinivalue_line(
        "markers",
        "real_auth: exercise the genuine node auth dependency instead of bypassing it",
    )


@pytest.fixture(autouse=True)
def restore_app_state() -> Iterator[None]:
    """Put `app.state` and `app.dependency_overrides` back as they were after each test.

    Every module here shares the one module-level `app`. Tests assign mocks to
    `app.state` (an Ollama client, a runtime) and a lifespan run leaves its own
    objects there, and nothing removed them: the next module saw the last one's
    mocks, which is why test_control_api_auth.py once needed
    `raise_server_exceptions=False` and could not pin a status (M-d3bfd9f043).
    Fixed here, at the source, for every test. The other autouse fixtures request
    this one so it is set up first and torn down last.
    """
    state = dict(app.state._state)
    overrides = dict(app.dependency_overrides)
    try:
        yield
    finally:
        app.state._state.clear()
        app.state._state.update(state)
        app.dependency_overrides.clear()
        app.dependency_overrides.update(overrides)


@pytest.fixture(autouse=True)
def fresh_completion_cache(restore_app_state: None) -> Iterator[None]:
    """Give every test a clean /infer memo.

    The route dependency attaches its CompletionCache to the module-level
    `app` object, where it persists across tests -- without this, one test's
    successful generation of a prompt reaches the next test as an already-
    answered hit and the mocked failure never runs.
    """
    app.state.completion_cache = CompletionCache()
    yield


@pytest.fixture(autouse=True)
def bypass_node_auth(request: pytest.FixtureRequest, restore_app_state: None) -> Iterator[None]:
    """Satisfy the node auth dependency for tests that are not about auth.

    Every route on the Node now requires `X-Network-Auth-Token`. Tests covering
    inference, telemetry, and sandbox behaviour should not each have to carry a
    credential -- that would test the auth layer repeatedly and obscure what they
    are actually asserting.

    Modules that *do* test authentication opt out with
    `pytestmark = pytest.mark.real_auth`, so the real dependency runs and the
    fail-closed behaviour stays pinned by `test_control_api_auth.py`.

    The override is popped rather than cleared so this never discards overrides
    installed by another fixture.
    """
    if request.node.get_closest_marker("real_auth"):
        yield
        return

    app.dependency_overrides[verify_node_auth] = lambda: None
    try:
        yield
    finally:
        app.dependency_overrides.pop(verify_node_auth, None)
