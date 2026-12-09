"""The judgements `scripts/verify_browser.py` makes about what a browser saw.

The browser half (`packages/website/e2e/browser-walkthrough.mjs`) reports what it
saw and decides nothing. Every verdict is made here, in Python, so each one can be
shown failing on a broken page without a browser, a build or a running process.
A judgement that only ever met passing input has not been shown to judge anything.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "verify_browser.py"


def _load() -> Any:
    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("verify_browser_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vb = _load()
StepFailedError = vb.StepFailedError
NODE_ID = vb.NODE_ID
MODEL = vb.SPOOF_MODEL


def _good() -> dict[str, Any]:
    """What a browser sees on a dashboard that works."""
    return {
        "browser": "Playwright's Chromium 1243",
        "dashboard": {
            "node_id": NODE_ID,
            "badge": "ACTIVE RUNTIME",
            "text": f"Host Contributor Dashboard Node ID: {NODE_ID} Contributed Requests 0",
            "requests_before": 0,
        },
        "playground": {
            "models": [MODEL],
            "reply": f"[spoof-ollama:{MODEL}:abc] hello there",
            "error": None,
        },
        "contribution": {"requests_after": 1},
        "control": {
            "stopped_badge": "STOPPED",
            "stopped_node_running": False,
            "started_badge": "ACTIVE RUNTIME",
            "started_node_running": True,
            "error": None,
        },
        "logs": {"connected": True, "text": "No sandbox logs yet."},
        "page_errors": [],
        "scan": {"responses": 40, "leaks": []},
        "remote": {
            "reply": None,
            "error": "The model catalogue was refused. This dashboard is in remote mode",
            "node_id": None,
            "chat_status": 401,
            "api": [
                {"path": "/api/node/telemetry", "status": 403},
                {"path": "/api/models", "status": 403},
                {"path": "/api/chat/completions", "status": 401},
            ],
        },
    }


def _with(path: str, value: Any) -> dict[str, Any]:
    observed = copy.deepcopy(_good())
    *parents, leaf = path.split(".")
    target = observed
    for key in parents:
        target = target[key]
    target[leaf] = value
    return observed


def test_a_working_dashboard_passes_every_judgement() -> None:
    assert vb.judge(_good()) == []


# -- telemetry poll (F16, F19) --------------------------------------------------


@pytest.mark.parametrize(
    ("path", "value", "says"),
    [
        ("dashboard.node_id", None, "Node ID"),
        ("dashboard.node_id", "local-host-node", "Node ID"),
        ("dashboard.badge", "UNREACHABLE", "ACTIVE RUNTIME"),
        ("dashboard.badge", None, "ACTIVE RUNTIME"),
    ],
)
def test_the_telemetry_poll_must_have_shown_the_real_node(path: str, value: Any, says: str) -> None:
    problems = vb.judge(_with(path, value))
    assert any(says in p for p in problems), problems


@pytest.mark.parametrize(
    "literal",
    [
        "SHA-256 VERIFIED",
        "Dampener Active",
        "ENABLED",
        "Zenoh / SharedMem IPC",
        "Sliding Window WAN",
        "Isolation: Active",
    ],
)
def test_an_unmeasured_literal_on_the_live_page_fails(literal: str) -> None:
    observed = _with("dashboard.text", f"Node ID: {NODE_ID} {literal}")
    assert any("unmeasured" in p for p in vb.judge(observed))


# -- playground (F17) -------------------------------------------------------------


def test_the_model_list_must_hold_the_stand_ins_model() -> None:
    assert any("model" in p for p in vb.judge(_with("playground.models", [])))


@pytest.mark.parametrize("reply", [None, "", "Hello! I am a helpful assistant."])
def test_the_reply_must_be_the_stand_ins(reply: str | None) -> None:
    assert any("reply" in p for p in vb.judge(_with("playground.reply", reply)))


def test_an_error_banner_beside_a_reply_still_fails() -> None:
    problems = vb.judge(_with("playground.error", "401 Unauthorized"))
    assert any("error" in p for p in problems)


# -- the credential stays on the server ------------------------------------------


def test_a_leaked_secret_fails() -> None:
    leaks = [{"url": "http://127.0.0.1:3000/api/status", "needle": "operator token"}]
    problems = vb.judge(_with("scan.leaks", leaks))
    assert any("operator token" in p and "/api/status" in p for p in problems)


def test_a_leak_seen_on_every_poll_is_reported_once() -> None:
    leak = {"url": "http://127.0.0.1:3000/api/node/telemetry", "needle": "node's control token"}
    problems = vb.judge(_with("scan.leaks", [leak] * 12))
    assert sum("control token" in p for p in problems) == 1


def test_a_scan_that_saw_no_responses_proves_nothing() -> None:
    assert any("scanned" in p for p in vb.judge(_with("scan.responses", 0)))


def test_the_jwt_shape_matches_a_jwt_and_not_ordinary_text() -> None:
    jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJwbGF5Z3JvdW5kIn0.c2lnbmF0dXJlLWJ5dGVz"
    assert vb.JWT_SHAPE.search(f'{{"token":"{jwt}"}}')
    assert not vb.JWT_SHAPE.search("eyJ is how base64 of '{\"' starts, and that is all")


# -- Contributed refreshes (F11) ---------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after"),
    [(None, 1), (0, None), (0, 0), (1, 1), (0, 2)],
)
def test_the_panel_must_go_from_zero_to_one_without_a_reload(
    before: int | None, after: int | None
) -> None:
    observed = _with("dashboard.requests_before", before)
    observed["contribution"]["requests_after"] = after
    assert any("Contributed" in p for p in vb.judge(observed))


# -- start/stop (F19) -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("control.stopped_badge", "ACTIVE RUNTIME"),
        ("control.stopped_node_running", True),
        ("control.stopped_node_running", None),
        ("control.started_badge", "STOPPED"),
        ("control.started_node_running", False),
        ("control.error", "Unexpected token < in JSON"),
    ],
)
def test_the_button_and_the_node_must_agree(path: str, value: Any) -> None:
    assert any("start/stop" in p for p in vb.judge(_with(path, value)))


# -- log viewer and uncaught exceptions (F19) ----------------------------------------


@pytest.mark.parametrize("text", ["Unexpected token 'd'", "SyntaxError: bad JSON"])
def test_a_parser_error_in_the_log_panel_fails(text: str) -> None:
    assert any("log" in p for p in vb.judge(_with("logs.text", text)))


def test_a_log_stream_that_never_connected_fails() -> None:
    assert any("log" in p for p in vb.judge(_with("logs.connected", False)))


def test_an_uncaught_exception_on_any_page_fails() -> None:
    problems = vb.judge(_with("page_errors", ["TypeError: x is undefined"]))
    assert any("TypeError" in p for p in problems)


# -- remote mode (F20, D18) ----------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("remote.reply", f"[spoof-ollama:{MODEL}:x] answered"),
        ("remote.error", None),
        ("remote.node_id", NODE_ID),
    ],
)
def test_remote_mode_must_serve_no_credentialed_answer(path: str, value: Any) -> None:
    assert any("remote" in p for p in vb.judge(_with(path, value)))


def test_remote_mode_must_say_refused_not_unreachable() -> None:
    """A deliberate refusal shown as an outage sends the visitor to the wrong fix."""
    observed = _with("remote.error", "Could not load model catalogue. Could not be reached.")
    assert any("remote" in p and "refused" in p for p in vb.judge(observed))


@pytest.mark.parametrize("status", [200, 500, 502, None])
def test_remote_chat_must_be_refused_not_failed(status: int | None) -> None:
    """A 5xx is a broken Scheduler, not D18's refusal; only a 4xx shows the gate."""
    assert any("remote" in p for p in vb.judge(_with("remote.chat_status", status)))


@pytest.mark.parametrize(
    "api",
    [
        [],
        [{"path": "/api/models", "status": 200}],
        [{"path": "/api/node/telemetry", "status": 502}],
    ],
)
def test_remote_credentialed_paths_must_answer_403(api: list[dict[str, Any]]) -> None:
    assert any("remote" in p for p in vb.judge(_with("remote.api", api)))


def test_an_unmeasured_literal_rendered_late_also_fails() -> None:
    """The log panel's snapshot is taken after every effect ran; it is checked too."""
    observed = _with("logs.text", "Gossip scouting ENABLED")
    assert any("unmeasured" in p for p in vb.judge(observed))


# -- the observation itself ------------------------------------------------------------


def test_a_missing_section_is_a_failure_not_a_crash() -> None:
    observed = _good()
    del observed["control"]
    assert any("control" in p for p in vb.judge(observed))


def test_an_error_from_the_browser_half_is_reported() -> None:
    problems = vb.judge({"error": "page.goto: net::ERR_CONNECTION_REFUSED"})
    assert any("ERR_CONNECTION_REFUSED" in p for p in problems)


# -- exit codes ----------------------------------------------------------------------


def test_no_browser_is_exit_3_not_a_pass(capsys: pytest.CaptureFixture[str]) -> None:
    code = vb.report_cannot_run("no Playwright Chromium and no Chrome")
    assert code == vb.EXIT_CANNOT_RUN == 3
    assert "UNVERIFIED" in capsys.readouterr().out


def test_no_website_dependencies_is_exit_3(tmp_path: Path) -> None:
    assert vb.missing_dependencies(tmp_path) is not None
    (tmp_path / "node_modules" / "playwright-core").mkdir(parents=True)
    (tmp_path / "node_modules" / "next").mkdir(parents=True)
    assert vb.missing_dependencies(tmp_path) is None


# -- the gate step -------------------------------------------------------------------
#
# The block between the markers in scripts/verify.sh is run for real, by bash, with
# a stand-in interpreter that prints what verify_browser.py would and exits with the
# code under test. What lands in PASSED, SKIPPED, FAILED and the receipt is read
# back, so these test what the gate does, not what its text looks like.

VERIFY = REPO_ROOT / "scripts" / "verify.sh"


def _browser_block() -> str:
    text = VERIFY.read_text(encoding="utf-8")
    block = re.search(r"# >>> browser step\n(.*?)# <<< browser step", text, re.S)
    assert block, "verify.sh lost its browser step block"
    return block.group(1)


def _run_block(tmp_path: Path, *, prints: str, code: int, quick: int = 0) -> dict[str, str]:
    fake = tmp_path / "fake-python"
    fake.write_text(f"#!/bin/sh\ncat <<'OUT'\n{prints}\nOUT\nexit {code}\n", encoding="utf-8")
    fake.chmod(0o755)
    script = (
        f'PY="{fake}"; REPO_ROOT="{tmp_path}"; QUICK={quick}\n'
        "PASSED=(); SKIPPED=(); FAILED=(); RECEIPT_STEPS=()\n"
        + _browser_block()
        + 'printf "PASSED=%s\\n" "${PASSED[*]-}"; printf "SKIPPED=%s\\n" "${SKIPPED[*]-}"\n'
        + 'printf "FAILED=%s\\n" "${FAILED[*]-}"; printf "RECEIPT=%s\\n" "${RECEIPT_STEPS[*]-}"\n'
    )
    result = subprocess.run(
        [bash(), "-c", script], capture_output=True, text=True, check=True, timeout=30
    )
    keys = ("PASSED=", "SKIPPED=", "FAILED=", "RECEIPT=")
    return dict(line.split("=", 1) for line in result.stdout.splitlines() if line.startswith(keys))


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the fake interpreter is sh")


@posix_only
def test_the_gate_records_a_pass_and_the_browser_that_ran_it(tmp_path: Path) -> None:
    out = _run_block(
        tmp_path, prints="      browser: Playwright's Chromium 158.0\nBROWSER: PASS", code=0
    )
    assert out["PASSED"] == "dashboard in a real browser"
    assert out["SKIPPED"] == "" and out["FAILED"] == ""
    receipt = json.loads(out["RECEIPT"])
    assert receipt == {
        "step": "dashboard in a real browser",
        "result": "pass",
        "browser": "Playwright's Chromium 158.0",
    }


@posix_only
def test_the_gate_records_exit_3_as_unverified_with_its_reason(tmp_path: Path) -> None:
    out = _run_block(
        tmp_path,
        prints="CANNOT RUN: no Playwright Chromium and no Chrome\nBROWSER: UNVERIFIED",
        code=3,
    )
    assert out["PASSED"] == "" and out["FAILED"] == ""
    assert out["SKIPPED"] == "dashboard in a real browser (no Playwright Chromium and no Chrome)"


@posix_only
def test_the_gate_records_a_failure(tmp_path: Path) -> None:
    out = _run_block(tmp_path, prints="FAIL  something\nBROWSER: FAIL", code=1)
    assert out["FAILED"] == "dashboard in a real browser"
    assert out["PASSED"] == ""
    assert json.loads(out["RECEIPT"])["result"] == "FAIL"


@posix_only
def test_quick_skips_it_without_running_it(tmp_path: Path) -> None:
    out = _run_block(tmp_path, prints="BROWSER: PASS", code=0, quick=1)
    assert out["SKIPPED"] == "dashboard in a real browser (--quick)"
    assert out["PASSED"] == ""


@posix_only
def test_a_quote_in_the_browser_name_cannot_break_the_receipt(tmp_path: Path) -> None:
    out = _run_block(tmp_path, prints='      browser: Chrome "beta" \\ 1\nBROWSER: PASS', code=0)
    assert json.loads(out["RECEIPT"])["browser"] == "Chrome beta  1"
