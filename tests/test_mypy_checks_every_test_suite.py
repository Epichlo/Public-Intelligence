"""The gate type-checks every Python test suite, at full strict, with no allowlist.

`scripts/verify.sh` ran mypy on each package's `src` and on the root `tests/`, but
never on `packages/node/tests` or `packages/scheduler/tests`: 181 errors in 32
scheduler test files and 74 in 25 node test files had accumulated unseen (2026-12-04
verifier finding). Both suites are now in the gate under their package's own config,
and the scheduler config's `tests.*` override that switched `disallow_untyped_defs`
off is gone, so a package test is held to the same strictness as root `tests/`.

There is no per-file allowlist: every file was cleaned. If one is ever added, this
test is where its size gets ratcheted; until then, any exclusion fails it.
"""

from __future__ import annotations

import re
import shlex
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _mypy_steps() -> list[list[str]]:
    text = (REPO / "scripts" / "verify.sh").read_text(encoding="utf-8")
    joined = text.replace("\\\n", " ")
    steps = []
    for ln in joined.splitlines():
        if re.match(r'\s*run_step "mypy', ln):
            steps.append(shlex.split(ln.strip()))
    assert steps, "found no mypy steps; this test is checking nothing"
    return steps


def _suites() -> list[str]:
    found = sorted(
        p.parent.relative_to(REPO).as_posix()
        for p in (REPO / "packages").glob("*/tests/__init__.py")
    )
    assert found, "found no package test suites; this test is checking nothing"
    return found


def test_every_package_test_suite_is_type_checked() -> None:
    steps = _mypy_steps()
    for suite in _suites():
        package = suite.split("/")[1]
        config = f"packages/{package}/pyproject.toml"
        hits = [s for s in steps if suite in s]
        assert hits, f"no gate mypy step checks {suite}"
        for argv in hits:
            assert "--exclude" not in argv, f"{suite} is checked with an exclusion: {argv}"
            # Either the package's own variable (expanded by the script) or its file.
            pkg_var = f"${{{package.upper()}_MYPY[@]}}"
            assert pkg_var in argv or config in argv, f"{suite} not under {config}: {argv}"


def test_package_configs_do_not_loosen_the_tests() -> None:
    for suite in _suites():
        package = suite.split("/")[1]
        data = tomllib.loads((REPO / "packages" / package / "pyproject.toml").read_text("utf-8"))
        mypy = data["tool"]["mypy"]
        assert mypy.get("strict") is True, package
        for override in mypy.get("overrides", []):
            modules = override.get("module", [])
            modules = [modules] if isinstance(modules, str) else modules
            assert not any(m.startswith("tests") for m in modules), (
                f"{package} loosens mypy for its tests: {override}"
            )


def test_every_type_checked_tree_is_also_checked_as_windows() -> None:
    """mypy is platform-aware; a POSIX-only call type-checks clean on Linux.

    The gate checked `src` as win32 but not the test suites, so 12 errors (signal.SIGKILL,
    os.killpg, os.getuid) passed every local gate and failed only the Windows CI legs,
    where mypy checks as win32 by default (D23).
    """
    steps = _mypy_steps()
    native = {argv[-1] for argv in steps if "--platform" not in argv}
    windows = {
        argv[argv.index("--platform") - 1]
        for argv in steps
        if "--platform" in argv and argv[argv.index("--platform") + 1] == "win32"
    }
    assert native, "found no native mypy steps; this test is checking nothing"
    assert native <= windows, f"not type-checked as win32: {sorted(native - windows)}"
