"""ROADMAP's Definition of Done, steps 2-6, against real processes.

Runs `scripts/verify_walkthrough.py`: a Scheduler process, a Node process, a Zenoh
session between them, a streamed completion, the host's own view of it, and a
Scheduler restart. See specs/walkthrough-is-a-check.md.

One machine, loopback only. It proves nothing about NAT or a second host.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "verify_walkthrough.py"

STEPS = [
    "2. node registers with measured hardware",
    "3. developer obtains a credential",
    "4. request reaches the node, tokens stream back",
    "5. host sees the request and credits",
    "+  a reply that breaks part-way is an error, and credits nobody",
    "6. restart preserves hosts and balances",
]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_walkthrough", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


walkthrough = _load()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process signalling; UNVERIFIED here")
def test_the_walkthrough_passes_against_real_processes() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT)], capture_output=True, text=True, timeout=240, check=False
    )

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    for step in STEPS:
        assert f"PASS  {step}" in output, output
    assert "WALKTHROUGH: PASS" in output
    assert "NOT PROVEN HERE" in output


def test_step_4_accepts_the_stand_ins_answer() -> None:
    walkthrough.check_streamed_text(
        "[spoof-ollama:ci-test-model:abc] echo of 4 chars", True, "ci-test-model"
    )
    walkthrough.check_streamed_text("Hello there.", True, "llama3.2:1b")


@pytest.mark.parametrize(
    ("text", "saw_done", "model"),
    [
        ("", True, "llama3.2:1b"),
        ("   \n", True, "llama3.2:1b"),
        ("Hello", False, "llama3.2:1b"),
        ('data: {"model":"llama3.2:1b","response":"Hi","done":false}', True, "llama3.2:1b"),
        ('{"response":"Hi"}', True, "llama3.2:1b"),
        ("partial\n[Error: The compute node's stream broke off.]", True, "llama3.2:1b"),
        ("some other text", True, "ci-test-model"),
    ],
    ids=["empty", "whitespace", "no-done", "sse-frame", "json-frame", "in-band-error", "not-spoof"],
)
def test_step_4_refuses_what_is_not_a_completion(text: str, saw_done: bool, model: str) -> None:
    with pytest.raises(walkthrough.StepFailedError):
        walkthrough.check_streamed_text(text, saw_done, model)


# --- a reply that breaks part-way (specs/stand-in-ollama-fails-midway.md) --------

_ERROR = {"message": "The compute node failed (status 500).", "type": "server_error"}


def _broken(**over: object) -> dict[str, object]:
    stream = {
        "status": 200,
        "text": "[spoof-ollama:ci-test-model:abc] echo",
        "error": _ERROR,
        "saw_done": False,
        "raw": 'data: {"choices": []}\n\ndata: {"error": {}}\n\n',
    }
    return {**stream, **over}


def test_the_broken_reply_check_accepts_text_then_an_error_event() -> None:
    walkthrough.check_broken_stream(**_broken())


@pytest.mark.parametrize(
    "over",
    [
        {"status": 502},
        {"text": ""},
        {"error": None},
        {"error": {"message": ""}},
        {"saw_done": True},
        {"raw": f"data: x {walkthrough.SPOOF_FAILURE_MARKER}"},
        {"error": {"message": f"boom {walkthrough.SPOOF_FAILURE_MARKER}"}},
        {"text": "partial\n[Error: the node failed]"},
    ],
    ids=[
        "not-200",
        "no-text-first",
        "no-error-event",
        "empty-error",
        "done-after-failure",
        "node-text-in-body",
        "node-text-in-error",
        "in-band-error",
    ],
)
def test_the_broken_reply_check_refuses_everything_else(over: dict[str, object]) -> None:
    with pytest.raises(walkthrough.StepFailedError):
        walkthrough.check_broken_stream(**_broken(**over))


def test_the_walkthrough_and_the_stand_in_agree_on_the_trigger_and_the_marker() -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import spoof_ollama  # type: ignore[import-not-found]

    assert walkthrough.SPOOF_FAIL_MIDWAY == spoof_ollama.FAIL_MIDWAY
    assert walkthrough.SPOOF_FAILURE_MARKER in spoof_ollama.FAIL_MIDWAY_ERROR
