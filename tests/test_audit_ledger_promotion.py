"""What enters `ledger.jsonl` from adjudication, end to end through the loaders.

`build_ledger.load_adjudicated` is the only path by which a judged defect reaches the
list Phase 2 fixes. Making it a no-op once left every other audit test green.
"""

import importlib.util
import json
import sys
import types
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / ".remediation" / "scripts"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"audit_{name}", SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_load_adjudicated_promotes_every_resolved_row(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        {
            "id": "M-1",
            "file": "a.py",
            "line": 1,
            "class": "contract",
            "severity": "high",
            "state": "open",
            "source": "model:contract",
        },
        {
            "id": "M-2",
            "file": "a.py",
            "line": 1,
            "class": "contract",
            "severity": "low",
            "state": "disputed",
            "source": "model:contract",
        },
    ]
    fake = types.ModuleType("adjudicate")
    fake.resolve = lambda: (rows, {})  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "adjudicate", fake)
    bl = _load("build_ledger")
    led = bl.Ledger({})
    assert bl.load_adjudicated(led) == 2
    # Same file, line and class, different claims: two findings, ids kept, not merged.
    assert [r["id"] for r in led.rows] == ["M-1", "M-2"]
    assert [r["state"] for r in led.rows] == ["open", "disputed"]


def test_requested_file_is_attached_and_first_pass_packet_is_unchanged(
    capsys: pytest.CaptureFixture[str],
) -> None:
    sys.path.insert(0, str(SCRIPTS))
    try:
        dispatch = _load("dispatch")
        plan = dispatch.load_plan()
        unit = next(u for u in plan["units"] if u["whole_file"] and u["language"] == "python")
        dispatch.cmd_packet(unit["id"], "contract")
        plain = capsys.readouterr().out
        dispatch.cmd_packet(unit["id"], "contract", "ruff.toml")
        with_file = capsys.readouterr().out
    finally:
        sys.path.remove(str(SCRIPTS))
    assert "REQUESTED FILE" not in plain
    assert with_file.startswith(plain.rstrip("\n"))
    assert "--- REQUESTED FILE: ruff.toml" in with_file


def test_record_reply_tags_rows_with_their_origin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    record = _load("record")
    out = tmp_path / "candidates.jsonl"
    monkeypatch.setattr(record, "CANDIDATES", out)
    plan = {"units": [{"id": "U-1", "path": "a.py"}]}
    reply = json.dumps(
        {
            "candidates": [
                {"line": 3, "claim": "c", "consequence": "x", "snippet": "s", "confidence": "high"}
            ]
        }
    )
    assert record.record_reply("U-1", "dead", reply, plan, {"followup": "reread"}) == 1
    row = json.loads(out.read_text().strip())
    assert row["followup"] == "reread" and row["lens"] == "dead" and row["line"] == 3


def test_resolve_reads_the_real_files_end_to_end(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # resolve() is the wrapper build_ledger calls. Replacing its body with an empty
    # result once dropped every model row while all decision-logic tests stayed green.
    sys.path.insert(0, str(SCRIPTS))
    try:
        adj = _load("adjudicate")
    finally:
        sys.path.remove(str(SCRIPTS))
    cand = {
        "unit_id": "U-1",
        "lens": "dead",
        "path": "a.py",
        "line": 2,
        "class": "dead",
        "claim": "c",
        "consequence": "x",
        "snippet": "s",
        "confidence": "high",
    }
    cands = tmp_path / "candidates.jsonl"
    cands.write_text(json.dumps(cand) + "\n")
    cid = adj.candidate_id(cand)
    verdicts = tmp_path / "adjudicated.jsonl"
    verdicts.write_text(
        json.dumps(
            {
                "id": cid,
                "verdict": "confirmed",
                "severity": "low",
                "reason": "line 2",
                "batch": "P-1",
                "pass": "primary",
            }
        )
        + "\n"
    )
    monkeypatch.setattr(adj, "CANDIDATES", cands)
    monkeypatch.setattr(adj, "VERDICTS", verdicts)
    rows, _ = adj.resolve()
    assert [r["candidate_id"] for r in rows] == [cid]


def test_fix_outcomes_override_ledger_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Phase 2 records what happened to each finding in fixes.jsonl, because the
    # ledger is regenerated from scratch and an edit to it would vanish.
    bl = _load("build_ledger")
    fixes = tmp_path / "fixes.jsonl"
    fixes.write_text(
        json.dumps({"id": "M-1", "outcome": "fixed", "evidence": "test x red then green"})
        + "\n"
        + json.dumps({"id": "M-2", "outcome": "not_reproduced", "evidence": "test y passes"})
        + "\n"
    )
    monkeypatch.setattr(bl, "FIXES", fixes)
    led = bl.Ledger({})
    led.add(id="M-1", file="a.py", line=1, state="open", severity="high")
    led.add(id="M-2", file="a.py", line=2, state="open", severity="high")
    led.add(id="M-3", file="a.py", line=3, state="open", severity="high")
    assert bl.apply_fixes(led) == 2
    assert [r["state"] for r in led.rows] == ["fixed", "not_reproduced", "open"]
    assert led.rows[0]["fix_evidence"] == "test x red then green"


def test_a_fix_for_an_unknown_id_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bl = _load("build_ledger")
    fixes = tmp_path / "fixes.jsonl"
    fixes.write_text(json.dumps({"id": "M-nope", "outcome": "fixed", "evidence": "e"}) + "\n")
    monkeypatch.setattr(bl, "FIXES", fixes)
    with pytest.raises(KeyError, match="M-nope"):
        bl.apply_fixes(bl.Ledger({}))


def _shared_id_ledger(bl: ModuleType) -> ModuleType:
    # Tool ids hash source|file|line|class, so bandit's B607 and B603 on one call
    # share an id. An outcome for one of them must not close the other.
    led = bl.Ledger({})
    for code in ("B607", "B603"):
        led.add(
            source="tool:bandit",
            file="a.py",
            line=7,
            state="open",
            severity="high",
            tool_code=code,
            **{"class": "security"},
        )
    ledger: ModuleType = led
    return ledger


def test_a_fix_naming_a_tool_code_closes_only_that_row(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bl = _load("build_ledger")
    led = _shared_id_ledger(bl)
    shared = led.rows[0]["id"]
    assert led.rows[1]["id"] == shared
    fixes = tmp_path / "fixes.jsonl"
    fixes.write_text(
        json.dumps({"id": shared, "tool_code": "B607", "outcome": "fixed", "evidence": "e1"})
        + "\n"
        + json.dumps({"id": shared, "tool_code": "B603", "outcome": "wont_fix", "evidence": "e2"})
        + "\n"
    )
    monkeypatch.setattr(bl, "FIXES", fixes)
    assert bl.apply_fixes(led) == 2
    assert [(r["tool_code"], r["state"]) for r in led.rows] == [
        ("B607", "fixed"),
        ("B603", "wont_fix"),
    ]
    assert [r["fix_evidence"] for r in led.rows] == ["e1", "e2"]


def test_a_fix_for_a_multi_code_id_without_a_tool_code_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bl = _load("build_ledger")
    led = _shared_id_ledger(bl)
    fixes = tmp_path / "fixes.jsonl"
    fixes.write_text(json.dumps({"id": led.rows[0]["id"], "outcome": "fixed", "evidence": "e"}))
    monkeypatch.setattr(bl, "FIXES", fixes)
    with pytest.raises(ValueError, match="tool_code"):
        bl.apply_fixes(led)
    assert [r["state"] for r in led.rows] == ["open", "open"]


def test_a_fix_naming_a_tool_code_the_id_lacks_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bl = _load("build_ledger")
    led = _shared_id_ledger(bl)
    fixes = tmp_path / "fixes.jsonl"
    fixes.write_text(
        json.dumps(
            {"id": led.rows[0]["id"], "tool_code": "B605", "outcome": "fixed", "evidence": "e"}
        )
    )
    monkeypatch.setattr(bl, "FIXES", fixes)
    with pytest.raises(KeyError, match="B605"):
        bl.apply_fixes(led)
