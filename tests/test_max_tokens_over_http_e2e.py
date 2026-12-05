"""`max_tokens` reaches Ollama as `num_predict` over the Scheduler's HTTP dial too.

`tests/test_openai_sdk.py` sees the cap arrive at the stand-in Ollama, but its
Scheduler routes over the mesh, so deleting `max_tokens` from the HTTP `/infer`
payload was caught only by the Scheduler's unit test (independent verifier). This
runs the walkthrough's real processes with mesh inference off, so every request
takes the HTTP path, and checks both that it did and that the cap arrived.

One machine, loopback, the stand-in Ollama.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import openai
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "verify_walkthrough.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_walkthrough_for_http", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


walkthrough = _load()
MODEL = walkthrough.SPOOF_MODEL

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX process signalling; UNVERIFIED on Windows"
)


@pytest.fixture(scope="module")
def http_network() -> Iterator[Any]:
    """The walkthrough's processes, with the Scheduler told never to use the mesh."""
    with tempfile.TemporaryDirectory(prefix="pi-http-max-tokens-") as scratch:
        walk = walkthrough.Walkthrough(Path(scratch), None, MODEL, mesh_inference=False)
        try:
            walk.make_signing_key()
            walk.start_spoof_ollama()
            walk.start_scheduler()
            walk.start_node()
            walk.step_2_registers_with_real_hardware()
            walk.step_3_developer_gets_a_credential()
            yield walk
        finally:
            walk.stop_all()


@pytest.fixture
def sdk(http_network: Any) -> Iterator[openai.OpenAI]:
    status, text = walkthrough.http(
        "POST",
        f"{http_network.scheduler_url}/v1/credentials",
        headers=http_network.operator_headers(),
        body={"tenant_id": "http-max-tokens", "ttl_hours": 1},
    )
    assert status == 201, text
    with openai.OpenAI(
        base_url=f"{http_network.scheduler_url}/v1",
        api_key=json.loads(text)["token"],
        max_retries=0,
        timeout=60,
    ) as client:
        yield client


def test_max_tokens_reaches_ollama_as_num_predict_over_http(
    http_network: Any, sdk: openai.OpenAI
) -> None:
    completion = sdk.chat.completions.create(
        model=MODEL, messages=[{"role": "user", "content": "Be brief."}], max_tokens=7
    )
    streamed = sdk.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "Be brief, streamed."}],
        max_tokens=9,
        stream=True,
    )
    text = "".join(c.choices[0].delta.content or "" for c in streamed if c.choices)

    log = (http_network.workdir / "scheduler.log").read_text(errors="replace")
    # The path under test is the one taken: HTTP both ways, the mesh never.
    assert "node_dispatch_http_stream" in log, log[-2000:]
    assert "node_dispatch_http" in log.replace("node_dispatch_http_stream", ""), log[-2000:]
    assert "node_dispatch_mesh" not in log, log[-2000:]

    assert "[num_predict=7]" in (completion.choices[0].message.content or "")
    assert "[num_predict=9]" in text


def test_temperature_reaches_ollama_over_http(http_network: Any, sdk: openai.OpenAI) -> None:
    """M-cfea309e1b over the HTTP dial: the mesh is off for this Scheduler."""
    completion = sdk.chat.completions.create(
        model=MODEL, messages=[{"role": "user", "content": "Be exact."}], temperature=0
    )
    streamed = sdk.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "Be exact, streamed."}],
        temperature=1.25,
        stream=True,
    )
    text = "".join(c.choices[0].delta.content or "" for c in streamed if c.choices)

    log = (http_network.workdir / "scheduler.log").read_text(errors="replace")
    assert "node_dispatch_mesh" not in log, log[-2000:]
    assert "[temperature=0.0]" in (completion.choices[0].message.content or "")
    assert "[temperature=1.25]" in text
