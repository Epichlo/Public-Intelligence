"""`.remediation/scripts/remaining.py` is the one count of what is left in the ledger.

Rounds used to count "remaining" with one-off classifiers that differed from round to
round, and open rows fell between them. These tests pin the area of each kind of path,
including the ones where rule order decides, and that the table leaves no row out.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / ".remediation" / "scripts" / "remaining.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("remaining_under_test", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


R = _load()


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        # shipped
        ("packages/node/src/node/runtime.py", "shipped"),
        ("packages/scheduler/src/scheduler/api/openai.py", "shipped"),
        ("packages/shared/src/pi_shared/mesh_auth.py", "shipped"),
        ("scripts/verify.sh", "shipped"),
        ("scripts/generate_status.py", "shipped"),
        ("install.sh", "shipped"),
        ("install.ps1", "shipped"),
        ("packages/node/Dockerfile", "shipped"),
        ("packages/scheduler/docker-compose.yml", "shipped"),
        ("docker-compose.test.yml", "shipped"),
        (".github/workflows/ci.yml", "shipped"),
        ("packages/node/.github/workflows/ci.yml", "shipped"),
        (".claude/hooks/require-proof-stop.py", "shipped"),
        # tests: a tests/ directory or a test file name, wherever it is
        ("packages/node/tests/test_runtime.py", "tests"),
        ("packages/node/tests/conftest.py", "tests"),
        ("tests/env_binding.py", "tests"),
        ("tests/test_wire_contract.py", "tests"),
        ("packages/website/src/lib/x.test.ts", "tests"),
        ("packages/website/src/components/y.test.tsx", "tests"),
        # docs
        ("README.md", "docs"),
        ("docs/decisions/D22-the-memo-is-per-tenant.md", "docs"),
        ("specs/TEMPLATE.md", "docs"),
        ("packages/node/docs/STATUS.md", "docs"),
        # order: docs before shipped, tests before docs
        ("packages/node/src/node/README.md", "docs"),
        ("scripts/README.md", "docs"),
        ("packages/node/tests/README.md", "tests"),
        # order: experimental and agent notes before everything
        ("experimental/node/transport.py", "experimental"),
        ("experimental/node/tests/test_transport.py", "experimental"),
        ("experimental/README.md", "experimental"),
        (".agents/explorer_2/handoff.md", "agent-notes"),
        (".agents/challenger_1/extended_stress_harness.py", "agent-notes"),
        # other
        ("packages/node/examples/demo.py", "other"),
        ("packages/node/deploy/public-intelligence-node.service", "other"),
        ("packages/node/pyproject.toml", "other"),
        ("packages/scheduler/.env.example", "other"),
        (".claude/settings.json", "other"),
        ("kilo.json", "other"),
        ("ruff.toml", "other"),
        (None, "other"),
        ("", "other"),
    ],
)
def test_area_of_each_kind_of_path(path: str | None, expected: str) -> None:
    assert R.area(path) == expected


def test_every_area_is_listed_in_the_table_columns() -> None:
    assert set(R.AREAS) == {"shipped", "tests", "docs", "experimental", "agent-notes", "other"}


def test_package_is_the_first_two_path_parts() -> None:
    assert R.package("packages/node/examples/demo.py") == "packages/node"
    assert R.package("packages/shared/pyproject.toml") == "packages/shared"
    assert R.package("scripts/verify.sh") is None
    assert R.package(None) is None


def test_the_table_counts_every_row_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [
        {"severity": "high", "state": "open", "file": "packages/node/src/node/a.py"},
        {"severity": "high", "state": "open", "file": "experimental/node/b.py"},
        {"severity": "medium", "state": "unresolved", "file": "packages/node/examples/demo.py"},
        {"severity": "medium", "state": "disputed", "file": "packages/node/tests/test_c.py"},
        {"severity": "medium", "state": "wont_fix", "file": ".agents/x.md"},
        {"severity": "low", "state": "some-new-state", "file": None},
    ]
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    assert R.main(["--ledger", str(ledger)]) == 0
    out = capsys.readouterr().out

    lines = {tuple(line.split()[:2]): line.split()[2:] for line in out.splitlines()}
    # columns: shipped tests docs experimental agent-notes other total
    assert lines[("high", "open")] == ["1", "0", "0", "1", "0", "0", "2"]
    assert lines[("medium", "unresolved")] == ["0", "0", "0", "0", "0", "1", "1"]
    assert lines[("medium", "disputed")] == ["0", "1", "0", "0", "0", "0", "1"]
    assert lines[("medium", "wont_fix")] == ["0", "0", "0", "0", "1", "0", "1"]
    # A state the script has never heard of is still a row of the table.
    assert lines[("low", "some-new-state")] == ["0", "0", "0", "0", "0", "1", "1"]
    assert out.splitlines()[0] == "ledger: 6 rows (ledger.jsonl)"
    all_line = next(line for line in out.splitlines() if line.startswith("all "))
    assert all_line.split()[1:] == ["1", "1", "0", "1", "1", "2", "6"]
    # The per-package table counts only open/unresolved/disputed.
    per_package = [line.split() for line in out.splitlines() if "(all areas)" in line]
    assert ["packages/node", "medium", "(all", "areas)", "0", "1", "1"] in per_package
    assert ["packages/node", "high", "(all", "areas)", "1", "0", "0"] in per_package
    assert not any(row[1] == "low" for row in per_package)
