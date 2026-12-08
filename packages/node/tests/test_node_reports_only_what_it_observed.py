"""The node's liveness, cache and settings report what is true, not what was assumed.

- M-9ecc5cca70: a Zenoh put into a dead transport returns without error, so stamping
  "publish ok" after it kept `is_connected()` true while nothing was being delivered.
  Seen over a real router: after the router closed, put() still returned and
  `session.info.routers_zid()` was empty.
- M-4ac954b684: with no endpoints the session opens in peer mode and succeeds with
  nobody reachable, and the open itself was taken as proof of a connection.
- M-d3d6bc4d17: a generation that started before `invalidate_model` could insert its
  completion after it, so the old digest's answer was memoised again.
- M-868c76fda4 / M-6a3eeacdaa: `[tcp/a:7447,tcp/b:7447]` (not JSON) became one literal
  endpoint, brackets included, and a non-list, non-string value became [].
- M-e8bae2cd13: the code reads ollama's typed responses (`response.models`,
  `model_data.model`), which ollama-python added in 0.4, but the floor was 0.2.
"""

from __future__ import annotations

import socket
import time
import tomllib
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import zenoh
from packaging.requirements import Requirement
from packaging.version import Version

from node.clients.zenoh_heartbeat import ZenohHeartbeatClient
from node.core.completion_cache import CompletionCache
from node.core.configuration import Settings
from node.models import Heartbeat


def _free_endpoint() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"tcp/127.0.0.1:{port}"


def _router(endpoint: str) -> zenoh.Session:
    config = zenoh.Config()
    config.insert_json5("listen/endpoints", f'["{endpoint}"]')
    config.insert_json5("mode", '"router"')
    config.insert_json5("scouting/multicast/enabled", "false")
    return zenoh.open(config)


def _heartbeat() -> Heartbeat:
    return Heartbeat(
        node_id="n1",
        timestamp=datetime.now(tz=UTC),
        queue_length=0,
        cpu_utilization=1.0,
        ram_available_gb=1.0,
        gpu_utilization=0.0,
        vram_available_gb=0.0,
    )


@pytest.fixture
def router_endpoint() -> Iterator[tuple[str, Any]]:
    endpoint = _free_endpoint()
    router = _router(endpoint)
    yield endpoint, router
    router.close()  # type: ignore[no-untyped-call]  # zenoh's close() is unannotated


def test_a_put_into_a_dead_transport_is_not_evidence(router_endpoint: tuple[str, Any]) -> None:
    endpoint, router = router_endpoint
    settings = Settings(
        node_id="n1",
        network_auth_token="t",
        zenoh_router_url=endpoint,
        zenoh_multicast_scouting=False,
    )
    client = ZenohHeartbeatClient(settings)
    client.start()
    try:
        time.sleep(0.5)
        client.publish(_heartbeat())
        assert client.is_connected()

        client.staleness_window_seconds = 0.5
        router.close()
        time.sleep(1.0)
        client.publish(_heartbeat())  # returns without error, as zenoh's put does
        assert not client.is_connected(), "a put to nobody refreshed the liveness clock"
    finally:
        client.stop()


def test_a_peer_session_with_nobody_reachable_is_not_connected() -> None:
    settings = Settings(node_id="n1", network_auth_token="t", zenoh_multicast_scouting=False)
    client = ZenohHeartbeatClient(settings)
    client.start()
    try:
        assert client.session is not None, "the session should still open"
        assert not client.is_connected(), "opening a session reached nobody"
    finally:
        client.stop()


def _peer_config(monkeypatch: pytest.MonkeyPatch, ipv6: bool) -> zenoh.Config:
    """The config a node with no endpoints opens its peer session with."""
    import node.clients.zenoh_heartbeat as hb

    seen: list[zenoh.Config] = []

    def fake_open(config: zenoh.Config) -> Any:
        seen.append(config)
        raise RuntimeError("stop here: only the config is under test")

    monkeypatch.setattr(hb, "_ipv6_listen_available", lambda: ipv6, raising=False)
    monkeypatch.setattr(zenoh, "open", fake_open)
    settings = Settings(node_id="n1", network_auth_token="t", zenoh_multicast_scouting=False)
    ZenohHeartbeatClient(settings).start()
    assert seen, "start() never opened a session"
    return seen[0]


def test_an_ipv4_only_host_listens_on_ipv4(monkeypatch: pytest.MonkeyPatch) -> None:
    """D23: zenoh's peer-mode default listener is tcp/[::]:0, which an IPv4-only host
    cannot bind. The node then never joined the mesh and only logged "deferred"."""
    config = _peer_config(monkeypatch, ipv6=False)
    assert config.get_json("listen/endpoints") == '["tcp/0.0.0.0:0"]'


def test_a_host_with_ipv6_keeps_zenohs_default_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _peer_config(monkeypatch, ipv6=True)
    assert "0.0.0.0" not in config.get_json("listen/endpoints")


def test_a_completion_started_before_an_invalidation_is_not_memoised() -> None:
    cache = CompletionCache()
    generation = cache.generation("m")  # taken when the request missed
    cache.invalidate_model("m")  # the tag's digest changed meanwhile
    cache.insert("m", "p", "answer from the old weights", generation=generation)
    assert cache.lookup("m", "p") is None


def test_a_completion_from_the_current_generation_is_memoised() -> None:
    cache = CompletionCache()
    cache.invalidate_model("other")
    cache.insert("m", "p", "answer", generation=cache.generation("m"))
    assert cache.lookup("m", "p") == "answer"


def test_a_bracketed_value_that_is_not_json_is_refused() -> None:
    with pytest.raises(ValueError, match="JSON"):
        Settings.parse_zenoh_peer_endpoints("[tcp/a:7447,tcp/b:7447]")


@pytest.mark.parametrize("value", [7447, {"a": 1}, None, 1.5])
def test_a_value_that_is_neither_list_nor_string_is_refused(value: object) -> None:
    with pytest.raises(ValueError, match="Expected a list"):
        Settings.parse_zenoh_peer_endpoints(value)


def test_a_valid_json_list_still_parses() -> None:
    parsed = Settings.parse_zenoh_peer_endpoints('["tcp/a:7447", "tcp/b:7447"]')
    assert parsed == ["tcp/a:7447", "tcp/b:7447"]


def test_the_ollama_floor_has_the_typed_responses_the_client_reads() -> None:
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    deps = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["dependencies"]
    (ollama,) = [Requirement(d) for d in deps if Requirement(d).name == "ollama"]
    floors = [Version(s.version) for s in ollama.specifier if s.operator in (">=", "==")]
    assert floors and min(floors) >= Version("0.4.0"), str(ollama.specifier)


def test_the_route_does_not_memoise_across_an_invalidation() -> None:
    """End to end: the refresh loop invalidates while a generation is running."""
    from unittest.mock import AsyncMock, patch

    from fastapi.testclient import TestClient

    from node.main import app
    from node.models import InferenceResponse

    cache = CompletionCache()

    async def generate_while_the_digest_changes(request: Any) -> InferenceResponse:
        cache.invalidate_model(request.model)
        return InferenceResponse(model=request.model, response="answer from the old weights")

    ollama = AsyncMock()
    ollama.generate.side_effect = generate_while_the_digest_changes
    with patch("node.main.Runtime", return_value=AsyncMock()), TestClient(app) as client:
        app.state.ollama_client = ollama
        app.state.completion_cache = cache
        reply = client.post("/infer", json={"model": "m", "prompt": "p"})
    assert reply.status_code == 200, reply.text
    assert cache.lookup("m", "p") is None, "memoised an answer from before the invalidation"
