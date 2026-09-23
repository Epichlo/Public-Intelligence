"""The audit's recorder must persist every field its packet asks readers for.

`.remediation/packets/prefix.txt` is a contract with the reader: it names exactly
which JSON fields a candidate carries. `.remediation/scripts/record.py` is the only
thing that turns a reply into a stored row. When those two disagree, the disagreement
is silent -- readers keep producing the field, the recorder keeps dropping it, and
nothing anywhere raises.

It has gone wrong twice, both found only by reading the stored rows and noticing they
looked wrong:

- `consequence` was never stored. The prefix spends a paragraph demanding a concrete
  one, all 1,049 candidates of the first phase-1 batch supplied one, and every one
  was discarded. It is the field that makes a claim adjudicable.
- `class` was read off the reply, which never carries it, so the derived `off_lens`
  flag was True on all 1,049 rows. A flag that fires on everything carries no signal.

A comment would not have caught either. This does.
"""

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
REM = REPO_ROOT / ".remediation"
PREFIX = REM / "packets" / "prefix.txt"

# Fields the recorder legitimately supplies itself rather than reading from a reply:
# the dispatch's own identity, and adjudication state the reader has no part in.
RECORDER_SUPPLIED = {"unit_id", "lens", "path", "class", "state"}


def declared_candidate_fields() -> set[str]:
    """Field names the prefix's JSON schema line asks a reader to emit."""
    text = PREFIX.read_text(encoding="utf-8")
    block = text.split('{"candidates"', 1)[1].split("Empty list", 1)[0]
    # Every key in the schema line, however its placeholder is spelled. Matching only
    # `"key":<...>` silently missed `"claim":"<...>"` and `"confidence":"high|..."`,
    # which is the same shape of bug this file exists to catch.
    return set(re.findall(r'"(\w+)"\s*:', block))


def _load_recorder() -> ModuleType:
    """Load `.remediation/scripts/record.py` by path.

    It is a script, not an installed module, so there is no import path to it. Saying
    that explicitly beats a sys.path insertion that mypy cannot follow and a reader
    cannot either.
    """
    spec = importlib.util.spec_from_file_location("audit_record", REM / "scripts" / "record.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def recorder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    record = _load_recorder()
    monkeypatch.setattr(record, "CANDIDATES", tmp_path / "candidates.jsonl")
    monkeypatch.setattr(record, "ESCALATED", tmp_path / "escalated.jsonl")
    return record


def test_prefix_declares_the_fields_this_test_knows_about() -> None:
    """If the packet contract grows a field, this test must notice rather than pass."""
    assert declared_candidate_fields() == {
        "line",
        "claim",
        "consequence",
        "snippet",
        "confidence",
    }


def test_every_declared_field_survives_recording(recorder: ModuleType) -> None:
    declared = declared_candidate_fields()
    reply = {
        "candidates": [
            {field: f"value-for-{field}" for field in declared if field != "line"} | {"line": 42}
        ]
    }

    written = recorder.record_reply(
        "U-0001", "security", json.dumps(reply), {"units": [{"id": "U-0001", "path": "a.py"}]}
    )
    assert written == 1

    rows = [
        json.loads(line)
        for line in recorder.CANDIDATES.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) == 1
    row = rows[0]

    missing = {f for f in declared if f not in row}
    assert not missing, f"recorder drops fields the packet asks for: {sorted(missing)}"

    dropped = {f for f in declared if f != "line" and row.get(f) != f"value-for-{f}"}
    assert not dropped, f"recorder stores a different value than the reader sent: {sorted(dropped)}"
    assert row["line"] == 42


def test_class_is_the_dispatched_lens_not_a_reply_field(recorder: ModuleType) -> None:
    """The lens IS the class. A reader is never asked for one and must not be trusted
    to supply it -- reading it off the reply is what made `off_lens` meaningless."""
    reply = {
        "candidates": [
            {
                "line": 1,
                "claim": "c",
                "consequence": "x",
                "snippet": "s",
                "confidence": "high",
                "class": "not-the-lens",
            }
        ]
    }
    recorder.record_reply(
        "U-0001", "concurrency", json.dumps(reply), {"units": [{"id": "U-0001", "path": "a.py"}]}
    )
    row = json.loads(recorder.CANDIDATES.read_text(encoding="utf-8").splitlines()[0])
    assert row["class"] == "concurrency"
    assert row["lens"] == "concurrency"
