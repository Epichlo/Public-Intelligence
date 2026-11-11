"""scripts/spoof_ollama.py speaks /api/generate the way real Ollama does.

It stands in for Ollama in docker-compose.test.yml's end-to-end job, so a framing it
gets wrong is a framing the node's client is never tested against.
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import spoof_ollama  # type: ignore[import-not-found]


@pytest.fixture
def base_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), spoof_ollama.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _generate(base_url: str, body: dict[str, object]) -> list[dict[str, object]]:
    request = urllib.request.Request(
        base_url + "/api/generate",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return [json.loads(line) for line in response.read().splitlines() if line.strip()]


def test_an_omitted_stream_field_streams_like_real_ollama(base_url: str) -> None:
    """M-710a0cd190: real /api/generate streams unless told `"stream": false`."""
    lines = _generate(base_url, {"model": spoof_ollama.MODEL_NAME, "prompt": "hi"})
    assert len(lines) > 1, lines
    assert lines[-1]["done"] is True
    assert all(line["done"] is False for line in lines[:-1])


def test_stream_false_is_one_body(base_url: str) -> None:
    lines = _generate(base_url, {"model": spoof_ollama.MODEL_NAME, "prompt": "hi", "stream": False})
    assert len(lines) == 1
    assert lines[0]["done"] is True


def test_a_model_it_does_not_host_is_a_404_like_real_ollama(base_url: str) -> None:
    """M-a7f5575bc3: any model name used to be accepted and echoed back."""
    request = urllib.request.Request(
        base_url + "/api/generate",
        data=json.dumps({"model": "not-pulled", "prompt": "hi"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(request, timeout=5)
    assert caught.value.code == 404
    assert "not found" in json.loads(caught.value.read())["error"]
