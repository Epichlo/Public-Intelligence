"""The adjudicator's bookkeeping must never invent a verdict.

`specs/audit-adjudication.md`: the ledger decides what Phase 2 fixes, and a candidate
wrongly marked rejected is never looked at again. So every path by which a verdict
could be *inferred* rather than *given* is closed here:

- a reply that skips a candidate records only what it answered; the skipped ones
  are retried, never given an inferred verdict;
- a rejection must argue from the code, or it is not accepted as a verdict;
- re-running ingestion records nothing twice;
- a claim about a line that no longer exists is settled as `stale` without a model,
  and a claim about a line that does exist is never settled that way.
"""

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / ".remediation" / "scripts"


def _load(name: str) -> ModuleType:
    """Load an audit script by path; it is a script, not an installed module."""
    spec = importlib.util.spec_from_file_location(f"audit_{name}", SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def adj() -> ModuleType:
    return _load("adjudicate")


def _cand(line: int, claim: str = "x is None here", lens: str = "contract") -> dict[str, Any]:
    return {
        "unit_id": "U-0001",
        "lens": lens,
        "path": "pkg/mod.py",
        "line": line,
        "class": lens,
        "claim": claim,
        "consequence": "TypeError at runtime",
        "snippet": "    total = usage.get('n') + 1",
        "confidence": "high",
        "state": "unadjudicated",
    }


def test_candidate_id_is_stable_and_content_derived(adj: ModuleType) -> None:
    a, b = _cand(10), _cand(10)
    assert adj.candidate_id(a) == adj.candidate_id(b)
    assert adj.candidate_id(a) != adj.candidate_id(_cand(11))
    assert adj.candidate_id(a).startswith("C-")


def test_stale_when_snippet_has_moved_away(adj: ModuleType) -> None:
    src = ["def f(usage):", "    return 0"] + ["pass"] * 20
    assert adj.is_stale(_cand(1), src)


def test_not_stale_when_snippet_is_within_window(adj: ModuleType) -> None:
    src = ["pass"] * 12 + ["    total = usage.get('n') + 1"] + ["pass"] * 5
    # Reported at 10, present at 13: inside the +-3 window.
    assert not adj.is_stale(_cand(10), src)


def test_not_stale_ignores_surrounding_whitespace(adj: ModuleType) -> None:
    src = ["total = usage.get('n') + 1"]
    assert not adj.is_stale(_cand(1), src)


def _reply(verdicts: list[dict[str, Any]]) -> str:
    return json.dumps({"verdicts": verdicts})


def test_reply_missing_a_candidate_keeps_what_it_did_answer(adj: ModuleType) -> None:
    ids = ["C-a", "C-b"]
    raw = _reply([{"id": "C-a", "verdict": "confirmed", "severity": "high", "reason": "line 3"}])
    with pytest.raises(adj.IncompleteReplyError, match="C-b") as info:
        adj.parse_reply(raw, ids)
    assert [v["id"] for v in info.value.verdicts] == ["C-a"]
    assert info.value.missing == ["C-b"]


def test_reply_naming_an_unknown_id_is_rejected(adj: ModuleType) -> None:
    raw = _reply(
        [
            {"id": "C-a", "verdict": "rejected", "reason": "line 4 checks `x`"},
            {"id": "C-zzz", "verdict": "rejected", "reason": "line 4 checks `x`"},
        ]
    )
    with pytest.raises(adj.ReplyError):
        adj.parse_reply(raw, ["C-a"])


def test_rejection_without_a_code_citing_reason_is_rejected(adj: ModuleType) -> None:
    raw = _reply([{"id": "C-a", "verdict": "rejected", "reason": "unlikely to matter"}])
    with pytest.raises(adj.ReplyError, match="cite"):
        adj.parse_reply(raw, ["C-a"])


def test_confirmation_without_severity_is_rejected(adj: ModuleType) -> None:
    raw = _reply([{"id": "C-a", "verdict": "confirmed", "reason": "line 3 derefs None"}])
    with pytest.raises(adj.ReplyError, match="severity"):
        adj.parse_reply(raw, ["C-a"])


def test_duplicate_must_point_at_another_candidate_in_the_batch(adj: ModuleType) -> None:
    raw = _reply([{"id": "C-a", "verdict": "duplicate", "duplicate_of": "C-a", "reason": "same"}])
    with pytest.raises(adj.ReplyError):
        adj.parse_reply(raw, ["C-a"])


def test_well_formed_reply_parses_including_fenced(adj: ModuleType) -> None:
    body = _reply(
        [
            {"id": "C-a", "verdict": "confirmed", "severity": "medium", "reason": "line 3"},
            {"id": "C-b", "verdict": "rejected", "reason": "line 2 returns early on `None`"},
            {"id": "C-c", "verdict": "duplicate", "duplicate_of": "C-a", "reason": "same line"},
        ]
    )
    got = adj.parse_reply("```json\n" + body + "\n```", ["C-a", "C-b", "C-c"])
    assert [v["verdict"] for v in got] == ["confirmed", "rejected", "duplicate"]


def test_batches_group_by_file_and_cap_size(adj: ModuleType) -> None:
    rows = [dict(_cand(i), id=f"C-{i:03d}") for i in range(1, 46)]
    other = dict(_cand(5), path="pkg/other.py", id="C-x")
    batches = adj.build_batches([*rows, other], "P", max_n=20)
    assert [len(b["candidates"]) for b in batches] == [20, 20, 5, 1]
    assert {b["path"] for b in batches[:3]} == {"pkg/mod.py"}
    assert batches[0]["id"] == "P-0001"


def test_ingest_is_idempotent(adj: ModuleType, tmp_path: Path) -> None:
    plan = {"batches": [{"id": "P-0001", "path": "pkg/mod.py", "candidates": ["C-a"]}]}
    (tmp_path / "P-0001.primary.json").write_text(
        _reply([{"id": "C-a", "verdict": "confirmed", "severity": "low", "reason": "line 1"}]),
        encoding="utf-8",
    )
    rows, esc = adj.ingest_replies(tmp_path, plan, "primary", done_batches=set())
    assert len(rows) == 1 and not esc
    again, esc2 = adj.ingest_replies(tmp_path, plan, "primary", done_batches={"P-0001"})
    assert again == [] and esc2 == []


def test_ingest_records_given_verdicts_and_escalates_only_the_skipped(
    adj: ModuleType, tmp_path: Path
) -> None:
    plan = {"batches": [{"id": "P-0001", "path": "pkg/mod.py", "candidates": ["C-a", "C-b"]}]}
    (tmp_path / "P-0001.primary.json").write_text(
        _reply([{"id": "C-a", "verdict": "confirmed", "severity": "low", "reason": "line 1"}]),
        encoding="utf-8",
    )
    rows, esc = adj.ingest_replies(tmp_path, plan, "primary", done_batches=set())
    assert [r["id"] for r in rows] == ["C-a"]
    assert len(esc) == 1 and esc[0]["batch"] == "P-0001" and esc[0]["missing"] == ["C-b"]


def test_ingest_escalates_a_confused_reply_whole(adj: ModuleType, tmp_path: Path) -> None:
    plan = {"batches": [{"id": "P-0001", "path": "pkg/mod.py", "candidates": ["C-a"]}]}
    (tmp_path / "P-0001.primary.json").write_text("not json", encoding="utf-8")
    rows, esc = adj.ingest_replies(tmp_path, plan, "primary", done_batches=set())
    assert rows == [] and len(esc) == 1


def test_skipped_candidate_is_retried_and_answered_ones_are_not(adj: ModuleType) -> None:
    plan = _plan_of({"id": "P-0001", "path": "a.py", "candidates": ["C-a", "C-b"]})
    verdicts = {"C-a": {"id": "C-a", "verdict": "rejected", "reason": "line 2", "batch": "P-0001"}}
    retry, needs, unresolved = adj.select_followups(plan, verdicts, {"P-0001"}, lambda p: True)
    assert retry == ["C-b"] and not needs and not unresolved


def test_ledger_row_carries_verdict_and_severity(adj: ModuleType) -> None:
    cand = dict(_cand(7), id="C-a")
    verdict = {"id": "C-a", "verdict": "confirmed", "severity": "high", "reason": "line 7"}
    row = adj.to_ledger_row(cand, verdict, disputed=False)
    assert row["id"].startswith("M-")
    assert row["severity"] == "high"
    assert row["file"] == "pkg/mod.py" and row["line"] == 7
    assert row["class"] == "contract" and row["source"] == "model:contract"
    assert row["confidence"] == "adjudicated" and row["state"] == "open"
    assert row["adjudication"] == "line 7"
    assert row["candidate_id"] == "C-a"


def test_disputed_ledger_row_is_marked_not_dropped(adj: ModuleType) -> None:
    cand = dict(_cand(7), id="C-a")
    verdict = {"id": "C-a", "verdict": "confirmed", "severity": "high", "reason": "line 7"}
    row = adj.to_ledger_row(cand, verdict, disputed=True)
    assert row["state"] == "disputed" and row["confidence"] == "disputed"


def _plan_of(*batches: dict[str, Any]) -> dict[str, Any]:
    return {"batches": list(batches)}


def test_need_gets_one_second_look_with_the_requested_file(adj: ModuleType) -> None:
    plan = _plan_of({"id": "P-0001", "path": "a.py", "candidates": ["C-a"]})
    verdicts = {
        "C-a": {
            "id": "C-a",
            "verdict": "need",
            "need": "pkg/b.py",
            "reason": "r",
            "batch": "P-0001",
        }
    }
    retry, needs, unresolved = adj.select_followups(plan, verdicts, set(), lambda p: True)
    assert needs == {"pkg/b.py": ["C-a"]} and not retry and not unresolved


def test_need_for_a_dotted_path_keeps_its_leading_dot(adj: ModuleType) -> None:
    plan = _plan_of({"id": "P-0001", "path": "a.py", "candidates": ["C-a"]})
    verdicts = {
        "C-a": {"id": "C-a", "verdict": "need", "need": ".remediation/x.py", "batch": "P-0001"}
    }
    _, needs, _ = adj.select_followups(plan, verdicts, set(), lambda p: True)
    assert needs == {".remediation/x.py": ["C-a"]}


def test_second_need_is_unresolved_not_dropped(adj: ModuleType) -> None:
    plan = _plan_of(
        {"id": "P-0001", "path": "a.py", "candidates": ["C-a"]},
        {"id": "P-0002", "path": "a.py", "candidates": ["C-a"], "with": "pkg/b.py"},
    )
    # The second look itself (P-0002) answered `need` again.
    verdicts = {
        "C-a": {
            "id": "C-a",
            "verdict": "need",
            "need": "pkg/c.py",
            "reason": "r",
            "batch": "P-0002",
        }
    }
    _, needs, unresolved = adj.select_followups(plan, verdicts, set(), lambda p: True)
    assert not needs and [u["id"] for u in unresolved] == ["C-a"]
    assert unresolved[0]["verdict"] == "unresolved"


def test_need_for_a_missing_file_is_unresolved(adj: ModuleType) -> None:
    plan = _plan_of({"id": "P-0001", "path": "a.py", "candidates": ["C-a"]})
    verdicts = {
        "C-a": {"id": "C-a", "verdict": "need", "need": "nope.py", "reason": "r", "batch": "P-0001"}
    }
    _, needs, unresolved = adj.select_followups(plan, verdicts, set(), lambda p: False)
    assert not needs and unresolved[0]["verdict"] == "unresolved"


def test_escalated_batch_is_retried_once_then_unresolved(adj: ModuleType) -> None:
    once = _plan_of({"id": "P-0001", "path": "a.py", "candidates": ["C-a", "C-b"]})
    retry, _, unresolved = adj.select_followups(once, {}, {"P-0001"}, lambda p: True)
    assert retry == ["C-a", "C-b"] and not unresolved
    twice = _plan_of(
        {"id": "P-0001", "path": "a.py", "candidates": ["C-a"]},
        {"id": "P-0002", "path": "a.py", "candidates": ["C-a"]},
    )
    retry, _, unresolved = adj.select_followups(twice, {}, {"P-0001", "P-0002"}, lambda p: True)
    assert not retry and [u["id"] for u in unresolved] == ["C-a"]


def test_unresolved_ledger_row_is_visible_with_its_own_state(adj: ModuleType) -> None:
    cand = dict(_cand(7), id="C-a")
    verdict = {"id": "C-a", "verdict": "unresolved", "reason": "still needs b.py"}
    row = adj.to_ledger_row(cand, verdict, disputed=False, unresolved=True)
    assert row["state"] == "unresolved" and row["confidence"] == "unresolved"
    assert row["severity"] == "medium"


def test_planned_but_unanswered_second_look_settles_nothing(adj: ModuleType) -> None:
    # The need came from P-0001; its second look P-0002 is planned but has not been
    # answered. That is pending work, not an unresolved candidate.
    plan = _plan_of(
        {"id": "P-0001", "path": "a.py", "candidates": ["C-a"]},
        {"id": "P-0002", "path": "a.py", "candidates": ["C-a"], "with": "pkg/b.py"},
    )
    verdicts = {"C-a": {"id": "C-a", "verdict": "need", "need": "pkg/b.py", "batch": "P-0001"}}
    retry, needs, unresolved = adj.select_followups(plan, verdicts, set(), lambda p: True)
    assert not retry and not needs and not unresolved


def test_escalated_second_look_is_retried_with_its_file(adj: ModuleType) -> None:
    plan = _plan_of(
        {"id": "P-0001", "path": "a.py", "candidates": ["C-a"]},
        {"id": "P-0002", "path": "a.py", "candidates": ["C-a"], "with": "pkg/b.py"},
    )
    verdicts = {"C-a": {"id": "C-a", "verdict": "need", "need": "pkg/b.py", "batch": "P-0001"}}
    retry, needs, unresolved = adj.select_followups(plan, verdicts, {"P-0002"}, lambda p: True)
    assert needs == {"pkg/b.py": ["C-a"]} and not retry and not unresolved


def test_need_for_a_pre_monorepo_path_resolves_to_its_new_home(adj: ModuleType) -> None:
    # Historical docs still say Node/... and Scheduler/...; those files moved under
    # packages/ on 2026-08-04. "Does not exist" would close a question about a file
    # that does exist.
    real = {"packages/node/src/node/core/transport.py", "packages/scheduler/pyproject.toml"}
    assert adj.resolve_need_path("Node/src/node/core/transport.py", real.__contains__) == (
        "packages/node/src/node/core/transport.py"
    )
    assert adj.resolve_need_path("./Scheduler/pyproject.toml", real.__contains__) == (
        "packages/scheduler/pyproject.toml"
    )
    assert adj.resolve_need_path("Node/gone.py", real.__contains__) is None


def test_select_followups_uses_the_resolved_path(adj: ModuleType) -> None:
    plan = _plan_of({"id": "P-0001", "path": "a.py", "candidates": ["C-a"]})
    verdicts = {"C-a": {"id": "C-a", "verdict": "need", "need": "Node/x.py", "batch": "P-0001"}}
    _, needs, unresolved = adj.select_followups(
        plan, verdicts, set(), {"packages/node/x.py"}.__contains__
    )
    assert needs == {"packages/node/x.py": ["C-a"]} and not unresolved


def test_need_relative_to_a_package_source_root_resolves(adj: ModuleType) -> None:
    real = {"packages/scheduler/src/scheduler/core/invites.py"}
    assert adj.resolve_need_path("scheduler/core/invites.py", real.__contains__) == (
        "packages/scheduler/src/scheduler/core/invites.py"
    )


def test_need_is_never_resolved_by_file_name_alone(adj: ModuleType) -> None:
    # Node/src/node/config.py does not exist; the scheduler's config.py is a different
    # file. Handing the judge the wrong file is worse than leaving the question open.
    real = {"packages/scheduler/src/scheduler/core/config.py"}
    assert adj.resolve_need_path("Node/src/node/config.py", real.__contains__) is None


def test_every_rejection_gets_a_second_opinion(adj: ModuleType) -> None:
    # The sampled overturn rate was 23% against a 10% limit, so no rejection is
    # trusted on one verdict: a rejected candidate is never looked at again.
    primary = [{"id": f"C-{i:03d}", "verdict": "rejected"} for i in range(50)]
    primary += [{"id": "C-hi", "verdict": "confirmed", "severity": "high"}]
    ids = adj.second_opinion_ids(primary, already=set())
    assert {f"C-{i:03d}" for i in range(50)} <= set(ids) and "C-hi" in ids


def test_second_opinion_skips_what_is_already_planned(adj: ModuleType) -> None:
    primary = [{"id": "C-a", "verdict": "rejected"}, {"id": "C-b", "verdict": "rejected"}]
    assert adj.second_opinion_ids(primary, already={"C-a"}) == ["C-b"]


def test_a_settled_candidate_is_never_retried(adj: ModuleType) -> None:
    # C-8d0741b1c0 was settled `unresolved` (batch null), then retried from an
    # escalated batch and confirmed: two primary terminal verdicts. A verdict the
    # bookkeeping itself settled is final.
    plan = _plan_of({"id": "P-0001", "path": "a.py", "candidates": ["C-a"]})
    verdicts = {"C-a": {"id": "C-a", "verdict": "unresolved", "reason": "x", "batch": None}}
    retry, needs, unresolved = adj.select_followups(plan, verdicts, {"P-0001"}, lambda p: True)
    assert not retry and not needs and not unresolved


def _v(cid: str, verdict: str, pass_: str = "primary", **kw: object) -> dict[str, Any]:
    return {"id": cid, "verdict": verdict, "pass": pass_, "batch": "B", **kw}


def _cands(*ids: str) -> dict[str, Any]:
    return {cid: dict(_cand(i + 1), id=cid) for i, cid in enumerate(ids)}


def _states(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {r["candidate_id"]: r["state"] for r in rows}


def test_resolve_confirmed_and_upheld_is_open(adj: ModuleType) -> None:
    rows = [
        _v("C-a", "confirmed", severity="high", reason="line 1"),
        _v("C-a", "confirmed", "second", severity="high", reason="line 1"),
    ]
    ledger, _ = adj.resolve_rows(_cands("C-a"), rows)
    assert _states(ledger) == {"C-a": "open"}


def test_resolve_confirmation_overturned_is_disputed(adj: ModuleType) -> None:
    rows = [
        _v("C-a", "confirmed", severity="high", reason="line 1"),
        _v("C-a", "rejected", "second", reason="line 2"),
    ]
    ledger, agree = adj.resolve_rows(_cands("C-a"), rows)
    assert _states(ledger) == {"C-a": "disputed"}
    assert agree["confirmed-high:overturned"] == 1


def test_resolve_rejection_overturned_enters_the_ledger_disputed(adj: ModuleType) -> None:
    rows = [
        _v("C-a", "rejected", reason="line 2"),
        _v("C-a", "confirmed", "second", severity="low", reason="line 1"),
    ]
    ledger, agree = adj.resolve_rows(_cands("C-a"), rows)
    assert _states(ledger) == {"C-a": "disputed"}
    assert agree["rejected:overturned"] == 1


def test_resolve_rejection_the_second_judge_cannot_decide_is_disputed(adj: ModuleType) -> None:
    rows = [_v("C-a", "rejected", reason="line 2"), _v("C-a", "unresolved", "second", reason="x")]
    ledger, _ = adj.resolve_rows(_cands("C-a"), rows)
    assert _states(ledger) == {"C-a": "disputed"}


def test_resolve_upheld_rejection_stays_out(adj: ModuleType) -> None:
    rows = [_v("C-a", "rejected", reason="line 2"), _v("C-a", "rejected", "second", reason="l 3")]
    ledger, _ = adj.resolve_rows(_cands("C-a"), rows)
    assert ledger == []


def test_resolve_unresolved_is_kept_visible(adj: ModuleType) -> None:
    ledger, _ = adj.resolve_rows(_cands("C-a"), [_v("C-a", "unresolved", reason="x")])
    assert _states(ledger) == {"C-a": "unresolved"}


def test_resolve_duplicate_attaches_to_its_target(adj: ModuleType) -> None:
    rows = [
        _v("C-a", "confirmed", severity="low", reason="line 1"),
        _v("C-b", "duplicate", duplicate_of="C-a", reason="same"),
    ]
    ledger, _ = adj.resolve_rows(_cands("C-a", "C-b"), rows)
    assert _states(ledger) == {"C-a": "open"}
    assert ledger[0]["also_flagged_by"] == ["C-b"]
