"""scripts/verify.sh runs the test suites under python3.11 and python3.12, not only compiles.

889336e put `cast(AsyncGenerator[str | bytes | memoryview[int], None], ...)` in a
node test. `memoryview` is subscriptable only from 3.14 and cast() evaluates its
argument, so the node suite failed two tests on CI's 3.11 and 3.12 legs. The local
gate ran 3.14 and only BYTE-COMPILED under the older interpreters, which that line
survives, so it said PASS.

These run the real script in the fake tree of test_verify_gate_records_what_it_ran.
The last one plants that exact cast and runs it under a real python3.11.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from posix_shell import bash
from test_verify_gate_records_what_it_ran import _bundle, _executable, _gate, _steps, _tree

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash script")

REPO_ROOT = Path(__file__).resolve().parent.parent
NOT_CI = {"GITHUB_ACTIONS": ""}


def test_each_older_interpreter_gets_a_venv_and_all_three_suites(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    result = _gate(root, env=NOT_CI)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _steps(_bundle(root))
    for py in ("python3.11", "python3.12"):
        for step in ("venv", "pytest (node)", "pytest (scheduler)", "pytest (root e2e)"):
            assert steps.get(f"{step} under {py}") == "pass", (step, py, sorted(steps))


def test_a_suite_that_fails_under_an_older_interpreter_fails_the_gate(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _executable(
        root / ".venv" / "compat" / "python3.11" / "bin" / "python",
        '#!/bin/sh\ncase "$*" in *packages/node/tests*) exit 1 ;; esac\nexit 0\n',
    )
    result = _gate(root, env=NOT_CI)
    assert result.returncode == 1, result.stdout
    bundle = _bundle(root)
    assert bundle["verdict"] == "FAIL"
    assert _steps(bundle)["pytest (node) under python3.11"] == "FAIL"


def test_a_venv_that_cannot_be_built_fails_the_gate(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _executable(root / "scripts" / "compat_venv.sh", "#!/bin/sh\nexit 1\n")
    result = _gate(root, env=NOT_CI)
    assert result.returncode == 1, result.stdout
    assert _steps(_bundle(root))["venv under python3.11"] == "FAIL"


def test_quick_mode_skips_only_the_root_suite_and_says_so(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    result = _gate(root, "--quick", env=NOT_CI)
    assert result.returncode == 0, result.stdout + result.stderr
    bundle = _bundle(root)
    assert "pytest (root e2e) under python3.11 (--quick)" in bundle["skipped"]
    assert "pytest (root e2e) under python3.11" not in _steps(bundle)
    assert _steps(bundle)["pytest (node) under python3.11"] == "pass"


def test_on_ci_the_matrix_runs_them_and_the_bundle_says_so(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    result = _gate(root, env={"GITHUB_ACTIONS": "true"})
    assert result.returncode == 0, result.stdout + result.stderr
    bundle = _bundle(root)
    assert "suites under python3.11 (CI matrix leg)" in bundle["skipped"]
    assert not any("under python3.11" in s for s in _steps(bundle) if not s.startswith("compile"))


def test_an_interpreter_that_is_not_installed_is_skipped_never_passed(tmp_path: Path) -> None:
    system = "/usr/bin:/bin"
    if shutil.which("python3.11", path=system):
        pytest.skip("python3.11 is in /usr/bin here, so it cannot be made absent")
    root = _tree(tmp_path)
    (tmp_path / "bin" / "python3.11").unlink()
    result = _gate(root, env={**NOT_CI, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{system}"})
    bundle = _bundle(root)
    assert "suites under python3.11 (not installed)" in bundle["skipped"], result.stdout
    assert not any(s.endswith("under python3.11") for s in _steps(bundle))


PLANTED = """from collections.abc import AsyncGenerator
from typing import cast


def test_planted() -> None:
    assert cast({annotation}, None) is None
"""
UNQUOTED = "AsyncGenerator[str | bytes | memoryview[int], None]"


@pytest.mark.skipif(shutil.which("python3.11") is None, reason="python3.11 not installed")
@pytest.mark.skipif(os.environ.get("GITHUB_ACTIONS") == "true", reason="CI runs a 3.11 leg")
@pytest.mark.parametrize(("annotation", "expected"), [(UNQUOTED, "FAIL"), (repr(UNQUOTED), "pass")])
def test_the_memoryview_cast_goes_red_under_a_real_python311(
    tmp_path: Path, annotation: str, expected: str
) -> None:
    # The real script builds (or reuses) the real cached venv, as the gate does.
    built = subprocess.run(
        [bash(), str(REPO_ROOT / "scripts" / "compat_venv.sh"), "python3.11"],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert built.returncode == 0, built.stdout + built.stderr
    real = REPO_ROOT / ".venv" / "compat" / "python3.11" / "bin" / "python"

    root = _tree(tmp_path)
    _executable(
        root / ".venv" / "compat" / "python3.11" / "bin" / "python",
        f'#!/bin/sh\nexec "{real}" "$@"\n',
    )
    planted = root / "packages" / "node" / "tests" / "test_planted.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(PLANTED.format(annotation=annotation), encoding="utf-8")

    result = _gate(root, "--quick", env=NOT_CI, timeout=300)
    assert _steps(_bundle(root))["pytest (node) under python3.11"] == expected, result.stdout
    if expected == "FAIL":
        assert "'memoryview' is not subscriptable" in result.stdout
