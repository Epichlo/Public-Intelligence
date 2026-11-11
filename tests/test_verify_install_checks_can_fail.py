"""scripts/verify_install.sh's checks can fail, and it cannot wander outside its sandbox.

- M-162f154ce9: when both mktemp calls failed, WORK was empty and the script went on,
  so the tree copy targeted /. EXECUTED here, with rsync and tar replaced by
  recorders, so even the old code cannot write anywhere.

The rest are STATIC checks of the script. The gate runs it for real on every pass,
but its red paths need a broken installer to show:
- M-02dc2e9dea: the dashboard leak check passed on a missing file or another key.
- M-c4e23b2c8b: the leak check was not repeated after the upgrade path.
- M-e002a56ad8: the --start check used fixed port 18080.
- M-7d491a9dbb: `install.sh --start` had no time bound.
- M-53c9d8fa77: any process answering on the port passed the health probe.
- M-8ab0994f14: the stop's result was discarded and the port never re-checked.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "verify_install.sh"
TEXT = SCRIPT.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
def test_a_failed_mktemp_stops_before_anything_is_copied(tmp_path: Path) -> None:
    fake = tmp_path / "bin"
    fake.mkdir()
    called = tmp_path / "called"
    (fake / "mktemp").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    for name in ("rsync", "tar"):
        (fake / name).write_text(
            f'#!/bin/sh\necho "$0 $*" >> "{called}"\nexit 1\n', encoding="utf-8"
        )
    for tool in fake.iterdir():
        tool.chmod(0o755)
    result = subprocess.run(
        ["bash", str(SCRIPT)],
        env={**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 1, result.stdout
    assert "could not create a scratch directory" in result.stdout
    assert not called.exists(), f"copied with an empty WORK: {called.read_text()}"


def test_the_dashboard_leak_check_needs_the_file_and_any_key() -> None:
    assert '[ -f "$WEB_ENV" ] || fail' in TEXT
    assert 'grep -qF -- "$FLEET" "$WEB_ENV"' in TEXT
    assert "^NODE_AUTH_TOKEN=${FLEET}" not in TEXT


def test_the_leak_check_runs_after_the_upgrade_too() -> None:
    upgrade = TEXT[TEXT.index("Path 2:") :]
    assert 'grep -qF -- "${FLEET}-rotated" "$WEB_ENV"' in upgrade


def test_the_start_check_uses_a_free_port_and_a_deadline() -> None:
    assert "START_PORT=18080" not in TEXT
    assert 's.bind(("127.0.0.1", 0))' in TEXT
    assert "with_deadline 300 bash -c" in TEXT


def test_the_port_is_silent_before_start_and_after_stop() -> None:
    start = TEXT.index("START_PORT=")
    assert TEXT.index('if answers "$START_PORT"; then', start) < TEXT.index("--start --skip-venv")
    assert "|| STOP_RC=$?" in TEXT
    assert '[ -n "$STOPPED" ] || fail' in TEXT
    assert '[ "$STOP_RC" -eq 0 ] || fail' in TEXT
