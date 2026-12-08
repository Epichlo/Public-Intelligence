"""Things that exist twice in this repo, and must not drift further apart.

Node and Scheduler are separate git repositories with no shared installable
package, so several modules exist as copies. CLAUDE.md has warned about this for a
while; the warning did not stop `autonomous_orchestrator.py` from diverging when a
fix landed on one copy only, and it did not stop `transport.py` reaching a 22-line
difference. A comment cannot enforce anything. A test can.

**These are ratchets, not gates.** Each pair has a recorded drift budget equal to
where it stands today. The tests fail when a pair drifts *further*, not because it
is drifted now — otherwise they would be red on arrival and get deleted. When you
converge a pair, lower its budget; the test then holds the new line.

`tests/test_mesh_protocol_parity.py` covers the one pair that is strictly identical
and round-trips real data through both copies. This file covers the rest.
"""

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

# Pairs of files that must stay compatible, with the number of differing
# significant lines tolerated today. LOWER THESE as pairs converge; never raise
# one without saying why in the commit message.
#
# Four pairs left this table on 2026-08-07 and the reason matters, because "the
# ratchet has fewer entries" reads like progress and here it is mostly relocation:
#
#   quantization, kv_cache, local_boundary, transport -> experimental/ (ROADMAP C2).
#     Still duplicated, still drifting, just no longer part of the shipped system.
#     Tracked below under EXPERIMENTAL_PAIRS so the drift does not vanish from view.
#   autonomous_orchestrator -> DELETED (ROADMAP 2.10). It returned
#     verification_passed=True for a stub that ran nothing.
DUPLICATE_PAIRS: dict[str, tuple[str, str, int]] = {
    # EMPTY, and that is the finish line rather than an oversight.
    #
    # `mesh_protocol` and `mesh_auth` left on 2026-08-09: they moved to
    # `packages/shared` (ROADMAP C8), so there is one copy and nothing to ratchet.
    # `tests/test_mesh_protocol_parity.py` now asserts the stronger property --
    # exactly one copy exists and the re-export shims stay thin -- which needs no
    # budget, because a pair held at zero drift is still one forgetful commit away
    # from drifting and the failure was silent.
    #
    # The other four (quantization, kv_cache, local_boundary, transport) moved to
    # `experimental/` under C2 and are still ratcheted below, because they are still
    # duplicated -- they just are not shipped.
}

# The same ratchet, applied to the quarantined copies. They are not shipped, so a
# regression here is not urgent -- but dropping them from measurement entirely would
# turn "we stopped tracking it" into "the drift went away".
EXPERIMENTAL_PAIRS: dict[str, tuple[str, str, int]] = {
    "quantization": (
        "experimental/node/quantization.py",
        "experimental/scheduler/quantization.py",
        0,
    ),
    "kv_cache": ("experimental/node/kv_cache.py", "experimental/scheduler/kv_cache.py", 2),
    "local_boundary": (
        "experimental/node/local_boundary.py",
        "experimental/scheduler/local_boundary.py",
        2,
    ),
    "transport": ("experimental/node/transport.py", "experimental/scheduler/transport.py", 22),
}


def _significant_lines(path: Path) -> list[str]:
    """Lines that carry meaning: no blanks, no comments, no import statements.

    Imports are excluded because the copies legitimately differ there -- one says
    `from node.` and the other `from scheduler.`. Everything else should converge.
    """
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("import ", "from ")):
            continue
        out.append(line)
    return out


def _drift(a: Path, b: Path) -> int:
    """Count significant lines present in one copy but not the other."""
    import difflib

    diff = difflib.unified_diff(_significant_lines(a), _significant_lines(b), lineterm="", n=0)
    return sum(
        1 for line in diff if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    )


# Both tables, in one parametrisation.
#
# EXPERIMENTAL_PAIRS was declared when C2 moved those modules and then PARAMETRIZED
# OVER NOTHING -- the dict existed, no test read it, and the commit message claimed
# "tests/test_source_parity.py still ratchets the experimental copies". It did not.
# A dead variable that a commit message describes as a check is worse than no
# variable, because it reads like coverage.
#
# Merged rather than duplicated into a second pair of tests, so a table added later
# cannot be forgotten in the same way: the parametrisation is over ALL_PAIRS.
ALL_PAIRS: dict[str, tuple[str, str, int]] = {**DUPLICATE_PAIRS, **EXPERIMENTAL_PAIRS}


def test_no_shipping_module_is_duplicated_any_more() -> None:
    """ROADMAP C8's finish line, asserted rather than left as an empty table.

    An empty parametrisation reports as SKIPPED, which reads like coverage and is
    exactly this project's failure mode. This says the thing out loud: the shipped
    tree has no duplicated module pairs left, and adding one back has to be a
    deliberate edit to `DUPLICATE_PAIRS` with a budget and a reason.
    """
    assert DUPLICATE_PAIRS == {}, (
        f"shipping code has duplicated pairs again: {sorted(DUPLICATE_PAIRS)}. "
        f"Prefer packages/shared over a drift budget -- a pair held at zero drift "
        f"is one forgetful commit from drifting, and mesh divergence fails silently."
    )


@pytest.mark.parametrize("name", sorted(ALL_PAIRS))
def test_duplicate_pair_has_not_drifted_further(name: str) -> None:
    """A duplicated module may not diverge beyond its recorded budget."""
    left, right, budget = ALL_PAIRS[name]
    a, b = REPO_ROOT / left, REPO_ROOT / right

    # A FAIL, not a skip (M-7418d22c16): a typo or a deletion used to turn the
    # ratchet into a SKIP that reads as fine. A converged pair is removed from the
    # table in the same change that deletes its second copy.
    assert a.exists() and b.exists(), (
        f"{name}: a listed copy is absent ({left} / {right}); fix the path or drop the pair"
    )

    actual = _drift(a, b)

    assert actual <= budget, (
        f"{name} drifted further apart: {actual} differing lines, budget {budget}.\n"
        f"  {left}\n  {right}\n"
        "Either apply the change to BOTH copies, or -- if the divergence is "
        "deliberate -- raise the budget in this file and say why in the commit."
    )


@pytest.mark.parametrize("name", sorted(ALL_PAIRS))
def test_duplicate_pair_budget_is_not_stale(name: str) -> None:
    """A converged pair must have its budget lowered, or the ratchet stops working.

    Without this, budgets only ever describe the worst the pair has ever been, and
    a pair could silently re-drift back up to an obsolete allowance.
    """
    left, right, budget = ALL_PAIRS[name]
    a, b = REPO_ROOT / left, REPO_ROOT / right

    assert a.exists() and b.exists(), (
        f"{name}: a listed copy is absent ({left} / {right}); fix the path or drop the pair"
    )

    actual = _drift(a, b)

    assert actual >= budget, (
        f"{name} is now at {actual} differing lines but its budget is still {budget}. "
        f"Lower the budget in {Path(__file__).name} to {actual} to hold the improvement."
    )


def test_gpu_info_pair_has_the_same_fields() -> None:
    """The two GPUInfo models are a wire contract, so their fields must match.

    Added as a deliberate fifth duplicate by roadmap 1.2. Structural equality is
    checkable here even though the files are not identical.
    """
    from node.models.gpu_info import GPUInfo as NodeGPUInfo
    from scheduler.models.node import GPUInfo as SchedulerGPUInfo

    # Annotation alone missed a field required on one side and defaulted on the
    # other, a renamed alias, or one side forbidding extra keys (M-c7070ef4cf).
    def shape(model: Any) -> dict[str, Any]:
        fields = {
            n: (str(f.annotation), f.is_required(), repr(f.default), f.alias, f.validation_alias)
            for n, f in model.model_fields.items()
        }
        return {"fields": fields, "extra": model.model_config.get("extra")}

    node_fields = shape(NodeGPUInfo)
    sched_fields = shape(SchedulerGPUInfo)

    assert node_fields == sched_fields, (
        "GPUInfo diverged between Node and Scheduler. These describe the same JSON "
        "object in a registration payload; a field on one side and not the other is "
        "a 422 the first time a real node registers."
    )


# --------------------------------------------------------------------------
# Tooling config, which is duplicated for the same reason the modules are
# --------------------------------------------------------------------------


def _ruff_block(pyproject: Path) -> dict[str, Any]:
    block: dict[str, Any] = tomllib.loads(pyproject.read_text(encoding="utf-8"))["tool"]["ruff"]
    return block


def test_both_packages_lint_under_identical_rules() -> None:
    """`ruff check ./Node ./Scheduler` must mean one thing, not two.

    Ruff resolves config per-directory, so divergent `[tool.ruff]` blocks meant the
    same file passed in one subtree and failed in the other -- ARG was enabled on
    Node only, and line-length differed by one. "Does this pass lint" had no single
    answer, which is how three ARG violations were dismissed as out-of-scope and
    reached main.
    """
    node = _ruff_block(REPO_ROOT / "packages" / "node" / "pyproject.toml")
    sched = _ruff_block(REPO_ROOT / "packages" / "scheduler" / "pyproject.toml")

    assert node == sched, (
        "The [tool.ruff] blocks in Node/pyproject.toml and Scheduler/pyproject.toml "
        "have diverged. They must stay byte-identical; a root config file is not an "
        "option because these are separate repositories."
    )

    # Everything else lints under the root ruff.toml, which must EXTEND the scheduler
    # block rather than restate it: packages/shared has no block of its own and
    # resolves to it, as do tests/, scripts/ and experimental/ (M-e445d8dbcc).
    shared = tomllib.loads(
        (REPO_ROOT / "packages" / "shared" / "pyproject.toml").read_text(encoding="utf-8")
    )
    assert "ruff" not in shared.get("tool", {}), (
        "packages/shared grew its own [tool.ruff] block, so it no longer lints under "
        "the same rules as node and scheduler"
    )
    root = tomllib.loads((REPO_ROOT / "ruff.toml").read_text(encoding="utf-8"))
    assert root.get("extend") == "packages/scheduler/pyproject.toml", (
        "ruff.toml no longer extends the scheduler's [tool.ruff]; the root, tests/, "
        "scripts/, experimental/ and packages/shared would lint under other rules"
    )


def test_both_packages_pin_the_same_tool_versions() -> None:
    """A tool version that differs between packages gives two answers again.

    Local ran ruff 0.16.0 while CI resolved 0.16.1, because CI installed them
    unpinned with `--upgrade`.
    """
    pins = {}
    for pkg in ("Node", "Scheduler", "Shared"):
        data = tomllib.loads(
            (REPO_ROOT / "packages" / pkg.lower() / "pyproject.toml").read_text(encoding="utf-8")
        )
        dev = data["project"].get("optional-dependencies", {}).get("dev")
        if dev is not None:
            # The whole list, floors included: filtering to `==` first hid a tool
            # that one side pinned and the other floored (M-4714265fca).
            pins[pkg] = sorted(dev)

    # packages/shared installs into the same venv and declares no dev tools; if it
    # ever does, they are held to the same pins (M-43dfb10668).
    assert pins.get("Shared", pins["Node"]) == pins["Node"], (
        f"packages/shared declares different dev tools: {pins['Shared']}"
    )
    assert pins["Node"] == pins["Scheduler"], (
        f"Pinned dev tools differ:\n  Node:      {pins['Node']}\n  Scheduler: {pins['Scheduler']}"
    )
    # Every tool the gate runs is pinned exactly, not just one of them.
    for tool in ("ruff", "mypy", "bandit", "pytest", "pytest-asyncio"):
        exact = [d for d in pins["Node"] if re.fullmatch(rf"{re.escape(tool)}==[\w.]+", d)]
        assert exact, f"{tool} must be pinned exactly (==), not floored (>=) or missing"


def test_every_package_declares_the_same_version() -> None:
    """One repository ships one version number.

    Found by hand during the v1.0.0 wrap-up: the three Python packages had been
    bumped to 1.0.0 and `packages/website/package.json` was still on the Next.js
    scaffold default of 0.1.0, so the release commit shipped two different
    answers to "what version is this". Nothing failed, because nothing looked --
    a version skew has no runtime symptom, which is exactly why it needs a
    ratchet rather than a reader.

    The website is deployed separately from the Python services, so this is not
    a packaging constraint; it is the claim that a tag names one tree.
    """
    versions: dict[str, str] = {}
    for pkg in ("shared", "node", "scheduler"):
        data = tomllib.loads(
            (REPO_ROOT / "packages" / pkg / "pyproject.toml").read_text(encoding="utf-8")
        )
        versions[f"packages/{pkg}"] = data["project"]["version"]

    website = json.loads(
        (REPO_ROOT / "packages" / "website" / "package.json").read_text(encoding="utf-8")
    )
    versions["packages/website"] = website["version"]

    distinct = set(versions.values())
    assert len(distinct) == 1, "packages declare different versions:\n  " + "\n  ".join(
        f"{name}: {version}" for name, version in sorted(versions.items())
    )


def test_ci_delegates_to_the_verify_script() -> None:
    """CI must not grow its own list of checks alongside scripts/verify.sh.

    Two lists is the condition that produced the original failure. This fails if a
    `run:` step in the test matrix invokes a linter or pytest directly instead of
    going through the one gate.
    """
    import yaml  # type: ignore[import-untyped]  # no stubs in the venv, as test_ci_workflow_hazards.py

    ci = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )

    # Every line of every `run:` script, comments dropped, matched on the tool name
    # anywhere: `python -m pytest`, `uv run ruff` and `npx` forms slipped past the
    # old start-of-line pattern (M-56f310b39c, M-7f70fee8e7).
    forbidden = [
        tool
        for job in ci["jobs"].values()
        for step in job.get("steps", [])
        for line in str(step.get("run") or "").splitlines()
        if line.strip() and not line.lstrip().startswith("#") and "verify" not in line
        for tool in re.findall(r"\b(ruff|mypy|bandit|pytest)\b", line)
    ]

    assert not forbidden, (
        f"ci.yml runs {sorted(set(forbidden))} directly. Add the check to "
        "scripts/verify.sh instead -- CI is supposed to call that and nothing else."
    )


# ---------------------------------------------------------------------------
# Gate coverage. Three times now the defect found was a check's ABSENCE rather
# than a check's failure: tests/ was unlinted until ROADMAP 2.9, tests/ was
# untyped and the website unchecked until C6/C7, and scripts/ -- which contains
# the gate itself -- was outside all of it until the same change.
#
# Each was invisible for the same reason: verify.sh is trusted as total and was
# silently partial. These tests make the NEXT such directory fail loudly when it
# is added, instead of two roadmap items later.
# ---------------------------------------------------------------------------

# Directories that hold Python and are deliberately not linted, with the reason.
# Adding a name here is a decision someone has to write down.
LINT_EXEMPT_DIRS = {
    ".venv": "third-party code",
    ".git": "not source",
    "docs": "prose; any Python here is illustrative",
    ".agents": "scratch output from a superseded agent harness; not imported by anything",
    ".kilo": "Agent Manager state; worktrees under .kilo/worktrees/ are nested repo checkouts linted in their own trees, not this one",
    "website-PublicIntelligence": "a separate git checkout that deploys to the live site; a nested repo linted in its own tree, not this one. Its only Python is vendored (node_modules/flatted/python/flatted.py)",
}


def _verify_script() -> str:
    return (REPO_ROOT / "scripts" / "verify.sh").read_text(encoding="utf-8")


def test_every_python_directory_is_linted_by_the_gate() -> None:
    """A top-level directory containing Python must be named in a ruff invocation.

    This is the ratchet for the pattern above. It does not check that the linting
    is *correct* -- only that the directory is not sitting outside "the only
    definition of does this pass" while appearing to be inside it.

    **Dotted directories used to be skipped outright**, which made this ratchet blind
    to the one place it mattered most: `.claude/hooks/` holds the code that decides
    whether a task may complete, and it would have been unlinted and unnoticed -- the
    same silent-partial failure a fourth time, in the enforcement layer itself. The
    walk now covers them, and the capture pattern allows a leading dot so `./.claude`
    counts as linted.
    """
    # Comment lines are dropped first: a commented-out ruff line lints nothing.
    script = "\n".join(
        ln for ln in _verify_script().splitlines() if not ln.lstrip().startswith("#")
    )
    # Every target of each ruff invocation, up to its first option: the lazy match
    # took only the first `./dir`, so `ruff check ./packages ./scripts` counted
    # packages alone (M-43aae0c365).
    linted: set[str] = set()
    for invocation in re.findall(r"-m ruff (?:check|format)([^\n]*)", script):
        for token in invocation.split():
            if token.startswith("-"):
                break
            if token.startswith("./"):
                linted.add(token[2:].split("/")[0])

    unlinted = []
    for child in sorted(REPO_ROOT.iterdir()):
        if not child.is_dir():
            continue
        if child.name in LINT_EXEMPT_DIRS:
            continue
        if not any(child.rglob("*.py")):
            continue
        if child.name not in linted:
            unlinted.append(child.name)

    assert not unlinted, (
        f"{unlinted} contain Python and are not passed to ruff by scripts/verify.sh. "
        f"Either add them to the gate or add them to LINT_EXEMPT_DIRS with a reason. "
        f"Currently linted: {sorted(linted)}"
    )


def test_experimental_is_linted_collected_and_run_as_its_own_step() -> None:
    """ROADMAP C2's real goal: the reported test count must mean something.

    Excluding `experimental/` from the gate entirely would let ~2,000 lines rot, and
    linting costs nothing. What C2 wanted was for the shipping test number to stop
    being inflated by suites covering features this product decided not to have.

    Until 2026-11-19 the tests were collected and never run, so a test strengthened
    against a mutation still protected nothing. Now they run as their OWN step, and
    the shipping suites never name `experimental`: the gate is stricter, and the
    shipping counts stay unmixed.
    """
    lines = [ln for ln in _verify_script().splitlines() if not ln.lstrip().startswith("#")]
    script = "\n".join(lines)
    assert "ruff check ./experimental" in script, "experimental/ is no longer linted"

    # Collected: an unimportable test -- what 'kept for v2' silently degraded into
    # when C2 first moved these -- fails the gate even if the run step is removed.
    assert "-m pytest ./experimental --collect-only" in script, (
        "experimental/ tests are no longer collected, so an unimportable one passes unnoticed."
    )
    assert 'run_step "pytest (experimental, unshipped)" "$PY" -m pytest ./experimental -q' in (
        script
    ), "experimental/ tests are no longer RUN, so strengthening one protects nothing."
    # Exactly once: a second run invocation elsewhere would mix them into another
    # step's count (M-65835c5b40).
    runs = [ln for ln in lines if "-m pytest ./experimental" in ln and "--collect-only" not in ln]
    assert len(runs) == 1, runs

    # The shipping suites, by step name, and the paths they run.
    for step in ("node", "scheduler", "root e2e"):
        found = [ln for ln in lines if f'run_step "pytest ({step})"' in ln]
        assert len(found) == 1, (step, found)
        assert "experimental" not in found[0], found[0]


def test_the_gate_type_checks_the_root_test_suite() -> None:
    """ROADMAP C7. mypy on tests/ is only meaningful because of the py.typed markers.

    Without them mypy answers `missing library stubs or py.typed marker` for every
    import into node and scheduler, so the step would pass while verifying nothing
    about the contract these tests assert. Both facts are checked together, because
    either one alone is a check that reports success for doing no work.
    """
    assert "-m mypy --config-file tests/mypy.ini tests" in _verify_script(), (
        "scripts/verify.sh no longer type-checks tests/ with tests/mypy.ini (ROADMAP C7); "
        "without a config it ran as 'Config File: Default' and checked almost nothing."
    )
    config = (REPO_ROOT / "tests" / "mypy.ini").read_text(encoding="utf-8")
    assert "strict = True" in config, "tests/mypy.ini is no longer strict"

    # pi_shared too: mesh_protocol and mesh_auth live there now (M-df62a0f57e).
    for package, module in (("node", "node"), ("scheduler", "scheduler"), ("shared", "pi_shared")):
        marker = REPO_ROOT / "packages" / package / "src" / module / "py.typed"
        assert marker.exists(), (
            f"{marker.relative_to(REPO_ROOT)} is missing. Without it, `mypy tests` "
            f"silently stops checking anything that crosses into {package}."
        )


def test_the_gate_checks_the_website() -> None:
    """ROADMAP C6. The website has a test script, a runner config, and gate steps."""
    # Comment lines are dropped first, as in the lint ratchet above: a commented-out
    # run_step line runs nothing, and a substring check passed with it commented.
    script = "\n".join(
        ln for ln in _verify_script().splitlines() if not ln.lstrip().startswith("#")
    )
    # The `run_step` lines themselves: the skip notice also says "website lint", so
    # a bare substring check passed with the lint step deleted.
    for step in ("website lint", "website tests"):
        assert f'run_step "{step}"' in script, (
            f"scripts/verify.sh no longer runs the {step} step (ROADMAP C6)."
        )

    package_json = json.loads(
        (REPO_ROOT / "packages" / "website" / "package.json").read_text(encoding="utf-8")
    )
    assert "test" in package_json["scripts"], "packages/website has no `test` script."

    # `tsc` as well as eslint. The C6 spec argued type-checking was unnecessary
    # because "eslint catches the errors that were actually present"; pointing tsc
    # at the tree immediately found 4 it had passed clean. Linting and type-checking
    # are different jobs.
    assert "typecheck" in package_json["scripts"], "packages/website has no `typecheck` script."
    assert 'run_step "website types"' in script, (
        "scripts/verify.sh no longer type-checks the website."
    )

    # `passWithNoTests: false` is what stops the step going green on zero test
    # files, which would be the same silent-partial failure in a new costume.
    config = (REPO_ROOT / "packages" / "website" / "vitest.config.mts").read_text(encoding="utf-8")
    assert "passWithNoTests: false" in config, (
        "vitest must not pass with no tests -- a green step that ran nothing is "
        "exactly what putting the website in the gate was meant to prevent."
    )


def test_ci_installs_what_the_gate_needs_to_avoid_skipping() -> None:
    """The website steps skip when node_modules is absent. CI must never skip them.

    Locally that skip is a deliberate kindness to Python-only contributors, and the
    summary line says which checks did not run. In CI it would be a green PASS over
    unchecked code, so CI installs the dependencies.
    """
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "npm ci" in ci, (
        "ci.yml does not install the website dependencies, so scripts/verify.sh "
        "will skip the website checks and still report PASS."
    )
