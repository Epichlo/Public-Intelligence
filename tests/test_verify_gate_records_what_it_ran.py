"""scripts/verify.sh, run for real inside a fake tree whose tools are stubs.

The gate's real run on every pass proves its green path. Its red paths need a
broken tool to show, so these copy the byte-identical script into a temporary tree
where `.venv/bin/python` is a stub: every check exits 0, `state_fingerprint.py
--receipt` answers from files the test writes, and each pytest call records the
environment it was given.

- M-9f99567d36: a failed fingerprint helper was written as `unknown` beside
  `verdict: pass`, its stderr discarded.
- M-08ba5ac7cc / M-7e00c6d3c0: commit and fingerprint were read once, AFTER the
  checks, so a tree changed mid-run was stamped with a PASS earned by other code.
- M-caa57b01f0 / M-1525dbb846: --quick, Windows and a missing install.sh left
  checks out without a SKIPPED entry, so the receipt read as complete.
- M-262c7c1bf6: the real installer run had no time bound; a stalled install hung
  the gate before any receipt was written.
- M-fe697e59f6: only five settings variables were cleared, so any other exported
  setting either package reads reached the suites. An ambient PYTHONPATH did too.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from node.core.configuration import Settings as NodeSettings
from posix_shell import bash
from process_kill import kill_hard
from pydantic import AliasChoices
from pydantic_settings import BaseSettings
from scheduler.core.config import Settings as SchedulerSettings

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash script")

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "verify.sh"

CLEAN = "a" * 40 + " " + "f" * 64 + " false\n"
EDITED = "a" * 40 + " " + "e" * 64 + " true\n"

STUB_PYTHON = r"""#!/usr/bin/env bash
case "${1:-}" in
    -V) echo "Python 3.13.0"; exit 0 ;;
    -c) echo "3.13"; exit 0 ;;
esac
case "$*" in
    *state_fingerprint.py*)
        n=$(cat "$FAKE_STATE/calls" 2>/dev/null || echo 0)
        n=$((n + 1))
        echo "$n" > "$FAKE_STATE/calls"
        if [ -f "$FAKE_STATE/receipt.fails" ]; then
            echo "git could not answer: stub failure" >&2
            exit 3
        fi
        if [ -f "$FAKE_STATE/receipt.$n" ]; then cat "$FAKE_STATE/receipt.$n"; else cat "$FAKE_STATE/receipt"; fi
        exit 0 ;;
    *"-m pytest"*)
        env > "$FAKE_STATE/env.$(echo "$*" | tr -c 'a-z' '_' | cut -c1-40)"
        exit 0 ;;
esac
exit 0
"""


def _executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _tree(tmp_path: Path, *, installer: bool = True) -> Path:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, root / "scripts" / "verify.sh")
    _executable(root / ".venv" / "bin" / "python", STUB_PYTHON)
    _executable(root / ".venv" / "bin" / "shellcheck", "#!/bin/sh\nexit 0\n")
    if installer:
        _executable(root / "install.sh", "#!/bin/sh\nexit 0\n")
        _executable(root / "scripts" / "verify_install.sh", "#!/bin/sh\nexit 0\n")
    state = tmp_path / "state"
    state.mkdir()
    (state / "receipt").write_text(CLEAN, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    # Other CI interpreters a runner may have on PATH: compiling the fake tree's
    # missing package dirs would fail, which is not what these tests are about.
    for name in ("python3.11", "python3.12", "python3.14"):
        _executable(bin_dir / name, "#!/bin/sh\nexit 0\n")
    # ...and the suites the gate runs under the older ones, in their cached venvs.
    _executable(root / "scripts" / "compat_venv.sh", "#!/bin/sh\nexit 0\n")
    for name in ("python3.11", "python3.12"):
        _executable(root / ".venv" / "compat" / name / "bin" / "python", "#!/bin/sh\nexit 0\n")
    return root


def _gate(
    root: Path, *args: str, env: dict[str, str] | None = None, timeout: float = 60
) -> subprocess.CompletedProcess[str]:
    tmp = root.parent
    base = {k: v for k, v in os.environ.items() if not k.startswith("VERIFY_")}
    return subprocess.run(
        [bash(), str(root / "scripts" / "verify.sh"), *args],
        env={
            **base,
            "PATH": f"{tmp / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "FAKE_STATE": str(tmp / "state"),
            **(env or {}),
        },
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _bundle(root: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (root / "zones" / "verified" / "latest.verified.json").read_text(encoding="utf-8")
    )
    return data


def _steps(bundle: dict[str, Any]) -> dict[str, str]:
    return {step["step"]: step["result"] for step in bundle["steps"]}


def test_the_harness_passes_when_every_stub_passes(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    result = _gate(root)
    assert result.returncode == 0, result.stdout + result.stderr
    bundle = _bundle(root)
    assert bundle["verdict"] == "pass"
    assert bundle["commit"] == "a" * 40
    assert bundle["state_fingerprint"] == "f" * 64
    assert bundle["working_tree_dirty"] is False
    assert "install.sh (real, throwaway copy)" in _steps(bundle)


# --- M-9f99567d36 ----------------------------------------------------------


def test_a_failed_fingerprint_helper_fails_the_gate_and_says_why(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (tmp_path / "state" / "receipt.fails").write_text("", encoding="utf-8")
    result = _gate(root)
    assert result.returncode == 1, result.stdout
    bundle = _bundle(root)
    assert bundle["verdict"] == "FAIL"
    assert bundle["state_fingerprint"] == "unknown"
    assert "git could not answer: stub failure" in result.stdout + result.stderr


@pytest.mark.parametrize(
    "line",
    ["", "abc\n", "a b\n", "a b maybe\n", "a b false extra\n"],
    ids=["empty", "one-field", "two-fields", "bad-dirty", "four-fields"],
)
def test_a_malformed_receipt_fails_the_gate(tmp_path: Path, line: str) -> None:
    root = _tree(tmp_path)
    (tmp_path / "state" / "receipt").write_text(line, encoding="utf-8")
    result = _gate(root)
    assert result.returncode == 1, result.stdout
    assert _bundle(root)["verdict"] == "FAIL"


# --- M-08ba5ac7cc / M-7e00c6d3c0 ------------------------------------------


def test_a_tree_changed_during_the_run_fails_and_records_what_was_checked(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path)
    state = tmp_path / "state"
    (state / "receipt.1").write_text(CLEAN, encoding="utf-8")
    (state / "receipt.2").write_text(EDITED, encoding="utf-8")
    result = _gate(root)
    assert result.returncode == 1, result.stdout
    bundle = _bundle(root)
    assert bundle["verdict"] == "FAIL"
    # The bundle names the tree the checks ran against, never the edited one.
    assert bundle["state_fingerprint"] == "f" * 64
    assert bundle["working_tree_dirty"] is False
    assert "changed while the gate ran" in result.stdout


def test_the_tree_is_measured_before_the_first_check(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    log = tmp_path / "state" / "order"
    stub = root / ".venv" / "bin" / "python"
    text = stub.read_text(encoding="utf-8")
    _executable(
        stub,
        text.replace("#!/usr/bin/env bash\n", f'#!/usr/bin/env bash\necho "$*" >> "{log}"\n', 1),
    )
    assert _gate(root).returncode == 0
    calls = [
        c
        for c in log.read_text(encoding="utf-8").splitlines()
        if c not in ("-V",) and not c.startswith("-c")
    ]
    assert "state_fingerprint.py" in calls[0], calls[:3]
    assert "state_fingerprint.py" in calls[-1], calls[-3:]


# --- M-caa57b01f0 / M-1525dbb846 ------------------------------------------


def test_quick_mode_lists_every_check_it_leaves_out(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    result = _gate(root, "--quick")
    assert result.returncode == 0, result.stdout + result.stderr
    bundle = _bundle(root)
    skipped = " ".join(bundle["skipped"])
    assert "pytest (root e2e)" in skipped
    assert "install.sh --dry-run" in skipped
    assert "install.sh (real, throwaway copy)" in skipped
    assert "DID NOT RUN" in result.stdout


def test_windows_lists_the_installer_checks_it_leaves_out(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _executable(tmp_path / "bin" / "uname", "#!/bin/sh\necho MINGW64_NT-10.0\n")
    result = _gate(root)
    assert result.returncode == 0, result.stdout + result.stderr
    skipped = " ".join(_bundle(root)["skipped"])
    assert "install.sh --dry-run" in skipped
    assert "install.sh (real, throwaway copy)" in skipped
    assert "pytest (root e2e)" not in skipped


def test_a_missing_installer_is_listed_as_not_run(tmp_path: Path) -> None:
    root = _tree(tmp_path, installer=False)
    result = _gate(root)
    assert result.returncode == 0, result.stdout + result.stderr
    skipped = " ".join(_bundle(root)["skipped"])
    assert "install.sh (real, throwaway copy)" in skipped


# --- M-262c7c1bf6 ----------------------------------------------------------


def test_a_stalled_installer_run_is_killed_and_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    child_pid = tmp_path / "state" / "child.pid"
    # A grandchild too: a stalled pip is a child of the installer, not the step itself.
    _executable(
        root / "scripts" / "verify_install.sh",
        f'#!/usr/bin/env bash\nsleep 120 &\necho $! > "{child_pid}"\nwait\n',
    )
    started = time.monotonic()
    try:
        result = _gate(root, env={"VERIFY_INSTALL_DEADLINE": "2"}, timeout=60)
    finally:
        if child_pid.exists():
            pid = int(child_pid.read_text(encoding="utf-8"))
            alive = _alive(pid)
            if alive:
                kill_hard(pid)
    assert time.monotonic() - started < 45
    assert result.returncode == 1, result.stdout
    bundle = _bundle(root)
    assert bundle["verdict"] == "FAIL"
    assert _steps(bundle)["install.sh (real, throwaway copy)"] == "FAIL"
    assert "timed out after 2s" in result.stdout + result.stderr
    assert not alive, "the stalled installer's child outlived the gate"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie still answers kill(0); ps says whether it has exited.
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


@pytest.mark.parametrize("value", ["0", "-5", "soon", ""])
def test_a_bad_installer_deadline_fails_the_step(tmp_path: Path, value: str) -> None:
    root = _tree(tmp_path)
    result = _gate(root, env={"VERIFY_INSTALL_DEADLINE": value})
    assert result.returncode == 1, result.stdout
    assert _steps(_bundle(root))["install.sh (real, throwaway copy)"] == "FAIL"


# --- M-fe697e59f6 ----------------------------------------------------------


def _env_names(cls: type[BaseSettings]) -> set[str]:
    """Every environment variable name `cls` reads, upper-cased."""
    prefix = str(cls.model_config.get("env_prefix", ""))
    names: set[str] = set()
    for field_name, field in cls.model_fields.items():
        alias = field.validation_alias
        if isinstance(alias, AliasChoices):
            names |= {choice for choice in alias.choices if isinstance(choice, str)}
        elif isinstance(alias, str):
            names.add(alias)
        else:
            names.add(prefix + field_name)
    return {name.upper() for name in names}


def test_every_setting_either_package_reads_is_cleared(tmp_path: Path) -> None:
    names = _env_names(NodeSettings) | _env_names(SchedulerSettings)
    assert len(names) > 50, names  # the derivation found the fields
    # Both classes match names case-insensitively, so a lower-case export counts too.
    exported = dict.fromkeys(names, "from-the-operator")
    exported["fleet_token"] = "lower-case"
    exported["SCHEDULER_NOT_YET_A_FIELD"] = "future"
    root = _tree(tmp_path)
    result = _gate(root, env=exported)
    assert result.returncode == 0, result.stdout + result.stderr
    dumps = sorted((tmp_path / "state").glob("env.*"))
    assert len(dumps) == 5, dumps  # experimental collect + run, node, scheduler, root
    for dump in dumps:
        seen = {
            line.split("=", 1)[0]
            for line in dump.read_text(encoding="utf-8").splitlines()
            if "=" in line
        }
        leaked = sorted(seen & set(exported))
        assert not leaked, f"{dump.name} received {leaked}"
        assert "PATH" in seen and "HOME" in seen


def test_an_ambient_pythonpath_does_not_reach_the_suites(tmp_path: Path) -> None:
    """PYTHONPATH puts modules ahead of the installed packages.

    An operator's PYTHONPATH (another checkout's src/, say) made the suites import
    code that is not this tree's, and the gate measured that code instead.
    """
    root = _tree(tmp_path)
    result = _gate(root, env={"PYTHONPATH": str(tmp_path / "elsewhere" / "src")})
    assert result.returncode == 0, result.stdout + result.stderr
    dumps = sorted((tmp_path / "state").glob("env.*"))
    assert len(dumps) == 5, dumps
    for dump in dumps:
        names = {ln.split("=", 1)[0] for ln in dump.read_text(encoding="utf-8").splitlines()}
        assert "PYTHONPATH" not in names, f"{dump.name} received PYTHONPATH"


# --- M-9f554f3fc5 ----------------------------------------------------------

UNTYPED = "def double(x):\n    return x * 2\n"


def test_the_type_checks_apply_strict_mode(tmp_path: Path) -> None:
    """mypy ran from the root with no config file, so `strict = true` never applied.

    The stub hands mypy calls to the real interpreter. Each package in the fake tree
    carries its real pyproject.toml and one untyped function, which only strict mode
    reports.
    """
    root = _tree(tmp_path)
    stub = root / ".venv" / "bin" / "python"
    text = stub.read_text(encoding="utf-8")
    _executable(
        stub,
        text.replace(
            'case "$*" in\n',
            f'case "$*" in\n    *"-m mypy"*) exec "{sys.executable}" "$@" ;;\n',
            1,
        ),
    )
    for pkg in ("shared", "node", "scheduler"):
        src = root / "packages" / pkg / "src" / f"fake_{pkg}"
        src.mkdir(parents=True)
        (src / "__init__.py").write_text(UNTYPED, encoding="utf-8")
        shutil.copy2(REPO_ROOT / "packages" / pkg / "pyproject.toml", root / "packages" / pkg)
    # The root tests/ directory, with its real config (it once ran with none).
    (root / "tests").mkdir()
    (root / "tests" / "test_fake.py").write_text(UNTYPED, encoding="utf-8")
    shutil.copy2(REPO_ROOT / "tests" / "mypy.ini", root / "tests" / "mypy.ini")
    result = _gate(root, timeout=300)
    steps = _steps(_bundle(root))
    for step in (
        "mypy (shared)",
        "mypy (node)",
        "mypy (scheduler)",
        "mypy (node, win32)",
        "mypy (scheduler, win32)",
        "mypy (tests)",
        "mypy (shared, win32)",
        "mypy (tests, win32)",
    ):
        assert steps[step] == "FAIL", f"{step} passed an untyped function:\n{result.stdout}"
