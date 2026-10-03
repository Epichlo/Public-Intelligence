"""The adjudicator's bookkeeping must never invent a verdict.

`specs/audit-adjudication.md`: the ledger decides what Phase 2 fixes, and a candidate
wrongly marked rejected is never looked at again. So every path by which a verdict
could be *inferred* rather than *given* is closed here:

- a reply that skips a candidate is escalated whole, not partially recorded;
- a rejection must argue from the code, or it is not accepted as a verdict;
- re-running ingestion records nothing twice;
- a claim about a line that no longer exists is settled as `stale` without a model,
  and a claim about a line that does exist is never settled that way.
"""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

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


def _cand(line: int, claim: str = "x is None here", lens: str = "contract") -> dict:
    row = {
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
    return row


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


def _reply(verdicts: list[dict]) -> str:
    return json.dumps({"verdicts": verdicts})


def test_reply_missing_a_candidate_is_rejected_whole(adj: ModuleType) -> None:
    ids = ["C-a", "C-b"]
    raw = _reply([{"id": "C-a", "verdict": "confirmed", "severity": "high", "reason": "line 3"}])
    with pytest.raises(adj.ReplyError, match="C-b"):
        adj.parse_reply(raw, ids)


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
    batches = adj.build_batches(rows + [other], "P", max_n=20)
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


def test_ingest_escalates_a_malformed_reply_without_recording(
    adj: ModuleType, tmp_path: Path
) -> None:
    plan = {"batches": [{"id": "P-0001", "path": "pkg/mod.py", "candidates": ["C-a", "C-b"]}]}
    (tmp_path / "P-0001.primary.json").write_text(
        _reply([{"id": "C-a", "verdict": "confirmed", "severity": "low", "reason": "line 1"}]),
        encoding="utf-8",
    )
    rows, esc = adj.ingest_replies(tmp_path, plan, "primary", done_batches=set())
    assert rows == []
    assert len(esc) == 1 and esc[0]["batch"] == "P-0001"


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
