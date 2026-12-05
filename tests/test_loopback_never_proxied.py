"""Loopback and local-network traffic never goes through an HTTP proxy.

httpx (and so the `ollama` client) and urllib both read HTTP_PROXY / HTTPS_PROXY /
ALL_PROXY from the environment, and neither bypasses 127.0.0.1 on its own. On a host
behind a corporate proxy that routed node -> Ollama and Scheduler -> node through the
proxy: the calls broke, and the prompts went to whoever runs the proxy.

The rule (docs/decisions/D21-local-traffic-is-never-proxied.md): a destination for
which `pi_shared.locality.host_is_local` is true is dialled directly; anything else
still honours the environment, so a remote https Scheduler behind a proxy works.

Every check here runs a recording stand-in for the proxy and a real target, both on
ephemeral loopback ports, and asserts which of the two the client actually reached.
The remote-URL case is the control: it proves the stand-in is really in the path,
so "the stand-in saw nothing" is not vacuous.
"""

from __future__ import annotations

import asyncio
import contextlib
import http.server
import json
import socketserver
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

_PROXY_VARS = (
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "ALL_PROXY",
    "all_proxy",
)
_NO_PROXY_VARS = ("NO_PROXY", "no_proxy")


class _Recorder(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        self.seen: list[bytes] = []
        super().__init__(("127.0.0.1", 0), _RecordingHandler)


class _RecordingHandler(socketserver.BaseRequestHandler):
    """Records the first bytes of every connection, then answers 502 and hangs up."""

    def handle(self) -> None:
        self.request.settimeout(2)
        try:
            head = self.request.recv(4096)
        except OSError:
            head = b""
        assert isinstance(self.server, _Recorder)
        self.server.seen.append(head)
        with contextlib.suppress(OSError):
            self.request.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")


class _Target(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        self.paths: list[str] = []
        super().__init__(("127.0.0.1", 0), _TargetHandler)


class _TargetHandler(http.server.BaseHTTPRequestHandler):
    """Answers any request with a JSON body every client under test accepts."""

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        assert isinstance(self.server, _Target)
        self.server.paths.append(self.path)
        body = json.dumps(
            {
                "models": [],
                "model": "m",
                "response": "ok",
                "requests_in_window": 0,
                "nodes_registered": 0,
                "failure_ratio_in_window": 0.0,
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._answer()

    def do_POST(self) -> None:
        self._answer()

    def log_message(self, *_args: object) -> None:
        return


def _serve(server: socketserver.BaseServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


@pytest.fixture
def proxy(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Recorder]:
    """A recording stand-in proxy that every proxy variable points at."""
    recorder = _Recorder()
    _serve(recorder)
    url = f"http://127.0.0.1:{_port(recorder)}"
    for name in _PROXY_VARS:
        monkeypatch.setenv(name, url)
    for name in _NO_PROXY_VARS:
        monkeypatch.delenv(name, raising=False)
    yield recorder
    recorder.shutdown()
    recorder.server_close()


@pytest.fixture
def target() -> Iterator[_Target]:
    server = _Target()
    _serve(server)
    yield server
    server.shutdown()
    server.server_close()


def _port(server: socketserver.TCPServer) -> int:
    return int(server.server_address[1])


def _assert_direct(proxy: _Recorder, target: _Target) -> None:
    assert proxy.seen == [], f"loopback traffic reached the proxy: {proxy.seen!r}"
    assert target.paths, "the request never reached the loopback target"


# --- the control: the stand-in really is in the path for a remote destination ------


def test_control_a_remote_https_scheduler_still_honours_the_proxy(proxy: _Recorder) -> None:
    from node.clients.scheduler import SchedulerClient, SchedulerError

    client = SchedulerClient(
        SimpleNamespace(  # type: ignore[arg-type]
            scheduler_url="https://scheduler.example.com",
            network_auth_token="",
            fleet_token="",
            invite_code="",
        )
    )
    with pytest.raises(SchedulerError):
        asyncio.run(client._send_request("GET", "/health"))
    assert proxy.seen, "a remote https Scheduler URL must still go through the proxy"
    assert proxy.seen[0].startswith(b"CONNECT scheduler.example.com:443")


def test_control_urllib_still_proxies_a_remote_url(proxy: _Recorder) -> None:
    import urllib.error
    import urllib.request

    from pi_shared.locality import LocalDirectProxyHandler

    opener = urllib.request.build_opener(LocalDirectProxyHandler())
    with pytest.raises(urllib.error.HTTPError) as raised:
        opener.open("http://scheduler.example.com/metrics", timeout=5)
    assert raised.value.code == 502
    assert proxy.seen, "a remote URL must still go through the proxy"
    assert proxy.seen[0].startswith(b"GET http://scheduler.example.com/metrics")


def test_urllib_handler_dials_loopback_directly(proxy: _Recorder, target: _Target) -> None:
    import urllib.request

    from pi_shared.locality import LocalDirectProxyHandler

    opener = urllib.request.build_opener(LocalDirectProxyHandler())
    with opener.open(f"http://127.0.0.1:{_port(target)}/x", timeout=5) as response:
        assert response.status == 200
    _assert_direct(proxy, target)


# --- the node -------------------------------------------------------------------


def test_node_to_ollama_over_loopback_is_never_proxied(proxy: _Recorder, target: _Target) -> None:
    from node.clients.ollama import OllamaClient

    client = OllamaClient(
        SimpleNamespace(  # type: ignore[arg-type]
            ollama_host=f"http://127.0.0.1:{_port(target)}",
            ollama_request_timeout_seconds=5.0,
            ollama_health_timeout_seconds=5.0,
        )
    )
    assert asyncio.run(client.health()) is True
    _assert_direct(proxy, target)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_node_to_a_loopback_scheduler_is_never_proxied(
    proxy: _Recorder, target: _Target, host: str
) -> None:
    from node.clients.scheduler import SchedulerClient

    client = SchedulerClient(
        SimpleNamespace(  # type: ignore[arg-type]
            scheduler_url=f"http://{host}:{_port(target)}",
            network_auth_token="",
            fleet_token="",
            invite_code="",
        )
    )
    response = asyncio.run(client._send_request("GET", "/health"))
    assert response.status_code == 200
    _assert_direct(proxy, target)


# --- the Scheduler --------------------------------------------------------------


def test_scheduler_to_a_loopback_node_is_never_proxied(proxy: _Recorder, target: _Target) -> None:
    from scheduler.core.node_dispatch import _http_infer_once

    result = asyncio.run(
        _http_infer_once(
            settings=SimpleNamespace(node_api_port=_port(target)),
            node_id="n",
            ip_address="127.0.0.1",
            model="m",
            prompt="a prompt the proxy must never see",
            token=None,
        )
    )
    assert result["response"] == "ok"
    _assert_direct(proxy, target)


def test_scheduler_stream_to_a_loopback_node_is_never_proxied(
    proxy: _Recorder, target: _Target
) -> None:
    from scheduler.core.node_dispatch import _open_http_stream

    async def go() -> None:
        stream = await _open_http_stream(
            settings=SimpleNamespace(node_api_port=_port(target)),
            ip_address="127.0.0.1",
            model="m",
            prompt="a prompt the proxy must never see",
            token=None,
        )
        await stream.aclose()

    asyncio.run(go())
    _assert_direct(proxy, target)


# --- the scripts ----------------------------------------------------------------


def test_watch_scheduler_to_a_loopback_scheduler_is_never_proxied(
    proxy: _Recorder, target: _Target
) -> None:
    from watch_scheduler import fetch  # type: ignore[import-not-found]

    payload, error = fetch(f"http://127.0.0.1:{_port(target)}", "t", 5.0)
    assert error is None, error
    assert payload is not None
    _assert_direct(proxy, target)


def test_verify_walkthrough_http_is_never_proxied(proxy: _Recorder, target: _Target) -> None:
    from verify_walkthrough import http  # type: ignore[import-not-found]

    status, _ = http("GET", f"http://127.0.0.1:{_port(target)}/health", timeout=5.0)
    assert status == 200
    _assert_direct(proxy, target)
