"""Hazards in .github/workflows/ci.yml that would have passed silently.

Static only: GitHub Actions does not run here.

- M-8738647708 / M-0b2725fa03: push and pull_request runs shared one concurrency
  group, so one cancelled the other although they test different trees. And a fork
  PR from a branch named `main` landed in main's push group.
- M-b90c056236: the Windows .env check accepted `NODE_ID=` with no value.
- M-8bdb950deb: the Windows cleanup missed the daemon itself, which a venv launcher
  runs as a child whose executable lives outside the install directory.
- M-136e8d7a1e: under bash -e, `code=$(curl ...)` aborted the retry loop on the first
  transport error.
"""

from __future__ import annotations

import re
from pathlib import Path

CI = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"
TEXT = CI.read_text(encoding="utf-8")


def test_push_and_pull_request_runs_do_not_share_a_group() -> None:
    match = re.search(r"^concurrency:\n  group: (.+)$", TEXT, re.MULTILINE)
    assert match, "no top-level concurrency group"
    group = match.group(1)
    assert "github.event_name" in group
    assert "github.event.pull_request.number" in group
    assert "head.ref" not in group, "a fork's branch name can collide with a real branch"


def _step(name: str) -> str:
    """The text of one step, from its `- name:` line to the next step."""
    start = TEXT.index(f"- name: {name}\n")
    following = TEXT.find("\n      - name: ", start + 1)
    return TEXT[start : following if following != -1 else len(TEXT)]


def test_the_windows_env_check_needs_values() -> None:
    run = _step("Assert positive evidence of a working install")
    assert re.search(r'"\^\$key=\\S"', run), run
    assert '"NODE_ID", "NODE_SCHEDULER_URL", "NODE_NETWORK_AUTH_TOKEN")' in run


def test_the_windows_cleanup_stops_the_launchers_children() -> None:
    run = _step("Stop the daemon the installer launched, then delete the copy")
    assert "ParentProcessId" in run


def test_the_completion_retry_survives_a_transport_error() -> None:
    run = _step("One request crosses gateway, scheduler, mesh and node")
    assignment = run[run.index("code=$(curl") :]
    assignment = assignment[: assignment.index("\n", assignment.index("-d '"))]
    assert assignment.rstrip().endswith("|| true"), assignment
