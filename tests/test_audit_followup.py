"""Phase 1's open queues: escalated `need` requests, and clean-unit resampling.

`specs/audit-adjudication.md` step 0. Resampling is the only measurement of phase 1's
misses: an empty reply is either a clean file or a reader that looked past a defect,
and only re-reading tells them apart. So the sample must be drawn by a fixed rule --
3 empty (unit, lens) pairs per 50 units, seeded -- never chosen by hand.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / ".remediation" / "scripts"


@pytest.fixture(scope="module")
def fu() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_followup", SCRIPTS / "followup.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


UNITS = [f"U-{i:04d}" for i in range(1, 121)]  # 120 units -> groups of 50, 50, 20


def test_three_empty_pairs_per_group_of_fifty(fu: ModuleType) -> None:
    empty = [(u, lens) for u in UNITS for lens in ("dead", "state")]
    picks = fu.choose_resamples(UNITS, empty, seed=7)
    by_group: dict[int, int] = {}
    for p in picks:
        by_group[p["group"]] = by_group.get(p["group"], 0) + 1
    assert by_group == {0: 3, 1: 3, 2: 3}


def test_only_empty_pairs_are_drawn_and_each_from_its_own_group(fu: ModuleType) -> None:
    empty = [("U-0003", "dead"), ("U-0060", "state"), ("U-0061", "dead")]
    picks = fu.choose_resamples(UNITS, empty, seed=7)
    assert {(p["unit"], p["lens"]) for p in picks} <= set(empty)
    groups = {p["unit"]: p["group"] for p in picks}
    assert groups.get("U-0003", 0) == 0 and groups.get("U-0060", 1) == 1


def test_draw_is_reproducible_from_the_seed(fu: ModuleType) -> None:
    empty = [(u, "dead") for u in UNITS]
    assert fu.choose_resamples(UNITS, empty, seed=7) == fu.choose_resamples(UNITS, empty, seed=7)
    assert fu.choose_resamples(UNITS, empty, seed=7) != fu.choose_resamples(UNITS, empty, seed=8)


def test_group_failure_needs_a_confirmed_resample_candidate(fu: ModuleType) -> None:
    resampled = [
        {"id": "C-1", "group": 0},
        {"id": "C-2", "group": 1},
        {"id": "C-3", "group": 1},
    ]
    verdicts = {"C-1": "rejected", "C-2": "rejected", "C-3": "confirmed"}
    assert fu.group_results(resampled, verdicts, groups=3) == {0: "pass", 1: "fail", 2: "pass"}


def test_two_consecutive_failing_groups_is_a_hole(fu: ModuleType) -> None:
    assert fu.has_hole({0: "pass", 1: "fail", 2: "fail", 3: "pass"})
    assert not fu.has_hole({0: "fail", 1: "pass", 2: "fail"})


def test_reread_takes_every_empty_code_and_test_pair_not_already_resampled(
    fu: ModuleType,
) -> None:
    paths = {
        "U-0001": "packages/node/src/node/x.py",
        "U-0002": "packages/node/tests/test_x.py",
        "U-0003": ".agents/worker/DISPATCH.md",
        "U-0004": "docs/OPERATING.md",
    }
    empty = [
        ("U-0001", "state"),
        ("U-0001", "dead"),
        ("U-0002", "test_integrity"),
        ("U-0003", "dead"),
        ("U-0004", "config"),
    ]
    already = {("U-0001", "dead")}
    picks = fu.reread_pairs(empty, paths, already)
    assert {(p["unit"], p["lens"]) for p in picks} == {
        ("U-0001", "state"),
        ("U-0002", "test_integrity"),
    }
    assert all(p["kind"] == "reread" for p in picks)


def test_file_kind_separates_notes_from_code(fu: ModuleType) -> None:
    assert fu.file_kind(".agents/m2_worker/DISPATCH.md") == "notes"
    assert fu.file_kind("docs/historical/x.md") == "notes"
    assert fu.file_kind("README.md") == "docs"
    assert fu.file_kind("tests/test_wire_contract.py") == "tests"
    assert fu.file_kind("packages/scheduler/tests/test_models/test_heartbeat.py") == "tests"
    assert fu.file_kind("scripts/watch_scheduler.py") == "code"
