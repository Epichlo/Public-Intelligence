"""Hazards in .github/workflows/ci.yml that would have passed silently.

GitHub Actions does not run here, so the workflow is PARSED as YAML and its structure
asserted, and where a step is bash it is RUN, with its external commands stubbed.

- M-8738647708 / M-0b2725fa03: push and pull_request runs shared one concurrency
  group, so one cancelled the other although they test different trees. And a fork
  PR from a branch named `main` landed in main's push group. Tested by evaluating the
  group expression for each event.
- M-136e8d7a1e: under bash -e, `code=$(curl ...)` aborted the retry loop on the first
  transport error. Tested by running the step under `bash -e` with a curl that fails
  once.
- M-b90c056236: the Windows .env check accepted `NODE_ID=` with no value.
- M-8bdb950deb: the Windows cleanup missed the daemon itself, which a venv launcher
  runs as a child whose executable lives outside the install directory.
  These two steps are PowerShell (`shell: pwsh`) and pwsh is not installed here, so
  they stay TEXT checks of the step's script, located through the parsed YAML.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]  # no stubs in the venv; parsed data is checked below
from posix_shell import bash

CI = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"
WORKFLOW: dict[Any, Any] = yaml.safe_load(CI.read_text(encoding="utf-8"))


def _step(name: str) -> dict[str, Any]:
    """The one step called `name`, from whichever job holds it."""
    found = [
        step
        for job in WORKFLOW["jobs"].values()
        for step in job.get("steps", [])
        if step.get("name") == name
    ]
    assert len(found) == 1, f"{len(found)} steps named {name!r}"
    step: dict[str, Any] = found[0]
    return step


def _lookup(context: dict[str, Any], dotted: str) -> Any:
    value: Any = context
    for part in dotted.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _evaluate(template: str, context: dict[str, Any]) -> str:
    """Render `${{ a.b || c.d }}` the way Actions does, for the subset ci.yml uses.

    Only dotted property access and `||` are supported. Anything else fails the test,
    so a later edit cannot slip an unevaluated expression past it.
    """

    def one(match: re.Match[str]) -> str:
        expression = match.group(1).strip()
        for operand in expression.split("||"):
            operand = operand.strip()
            assert re.fullmatch(r"[A-Za-z_][\w.-]*", operand), f"unsupported: {expression}"
            value = _lookup(context, operand)
            if value:  # `||` yields the first truthy operand
                return str(value)
        return ""

    return re.sub(r"\$\{\{(.*?)\}\}", one, template)


def _group(event: str, ref_name: str, pr_number: int | None = None, head_ref: str = "") -> str:
    context = {
        "github": {
            "workflow": WORKFLOW["name"],
            "event_name": event,
            "ref_name": ref_name,
            "ref": f"refs/pull/{ref_name}" if pr_number else f"refs/heads/{ref_name}",
            "head_ref": head_ref,  # the PR's source branch; empty on push
            "event": {"pull_request": {"number": pr_number}} if pr_number else {},
        }
    }
    group = WORKFLOW["concurrency"]["group"]
    assert isinstance(group, str)
    return _evaluate(group, context)


def test_push_and_pull_request_runs_do_not_share_a_group() -> None:
    assert WORKFLOW["concurrency"]["cancel-in-progress"] is True
    push_feature = _group("push", "feature-x")
    # A pull_request run's ref_name is "<N>/merge"; head_ref is its source branch.
    pr_from_feature = _group("pull_request", "5/merge", pr_number=5, head_ref="feature-x")
    assert push_feature != pr_from_feature


def test_a_fork_branch_named_main_does_not_cancel_mains_push_run() -> None:
    fork_pr = _group("pull_request", "7/merge", pr_number=7, head_ref="main")
    assert fork_pr != _group("push", "main")


def test_two_fork_prs_from_branches_both_named_main_do_not_cancel_each_other() -> None:
    first = _group("pull_request", "7/merge", pr_number=7, head_ref="main")
    second = _group("pull_request", "8/merge", pr_number=8, head_ref="main")
    assert first != second, "PRs keyed on the head branch name share one group"


def test_a_newer_push_to_one_branch_still_supersedes_the_older() -> None:
    assert _group("push", "main") == _group("push", "main")
    assert _group("pull_request", "5/merge", 5) == _group("pull_request", "5/merge", 5)
    assert _group("pull_request", "5/merge", 5) != _group("pull_request", "6/merge", 6)


@pytest.mark.skipif(sys.platform == "win32", reason="runs a bash step")
def test_the_completion_retry_survives_a_transport_error(tmp_path: Path) -> None:
    step = _step("One request crosses gateway, scheduler, mesh and node")
    assert step.get("shell", "bash") == "bash"
    script = tmp_path / "step.sh"
    script.write_text(step["run"], encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "curl-calls"
    stubs = {
        # First call: connection refused (exit 7, http_code 000). Then a 200 and a body.
        "curl": f"""#!/bin/sh
n=$(cat "{calls}" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "{calls}"
out=""; while [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done
if [ "$n" -eq 1 ]; then printf 000; exit 7; fi
echo '{{}}' > "$out"; printf 200
""",
        "jq": "#!/bin/sh\nexit 0\n",
        "sleep": "#!/bin/sh\nexit 0\n",
        "docker": "#!/bin/sh\nexit 0\n",
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)

    # Actions runs `run:` steps as `bash --noprofile --norc -eo pipefail {0}`.
    result = subprocess.run(
        [bash(), "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert calls.read_text().strip() == "2", "the loop did not retry after the transport error"


# --- PowerShell steps: TEXT checks only. pwsh is not installed on this machine, so
# --- these cannot be run; they read the step's script from the parsed workflow.


def test_the_windows_env_check_needs_values() -> None:
    step = _step("Assert positive evidence of a working install")
    assert step["shell"] == "pwsh"
    run = step["run"]
    assert re.search(r'"\^\$key=\\S"', run), run
    assert '"NODE_ID", "NODE_SCHEDULER_URL", "NODE_NETWORK_AUTH_TOKEN")' in run


def test_the_windows_cleanup_stops_the_launchers_children() -> None:
    step = _step("Stop the daemon the installer launched, then delete the copy")
    assert step["shell"] == "pwsh"
    assert "ParentProcessId" in step["run"]
