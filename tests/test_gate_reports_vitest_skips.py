"""A website test that did not run is UNVERIFIED in the gate's receipt, never a pass.

`packages/website/src/dashboard-processes.test.ts` has two checks that need a
non-loopback IPv4 address: they connect from the LAN to prove no credential reaches
a LAN peer. A runner without one skipped them with `it.skipIf(LAN === null)`, and
vitest's exit code is 0 either way, so `website tests` went green in the receipt
having not run the two checks D18 most depends on. A loopback alias (127.0.0.2) is
not a substitute: it is loopback, so server.mjs would rightly stamp it.

So the gate asks vitest for a JSON report and `scripts/vitest_skips.py` turns every
skipped test into an entry in the receipt's `skipped` list, prefixed UNVERIFIED.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "vitest_skips.py"
VERIFY = REPO_ROOT / "scripts" / "verify.sh"
PROCESSES_TEST = REPO_ROOT / "packages" / "website" / "src" / "dashboard-processes.test.ts"


def _report(tmp_path: Path, results: list[dict[str, object]], pending: int | None = None) -> Path:
    skipped = sum(1 for r in results if r["status"] in {"skipped", "pending", "todo"})
    report = {
        "numTotalTests": len(results),
        "numPendingTests": skipped if pending is None else pending,
        "numTodoTests": 0,
        "testResults": [
            {
                "name": str(REPO_ROOT / "packages/website/src/dashboard-processes.test.ts"),
                "assertionResults": results,
            }
        ],
    }
    path = tmp_path / "vitest.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def _run(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), str(path)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_skipped_test_is_reported_unverified_with_its_reason(tmp_path: Path) -> None:
    path = _report(
        tmp_path,
        [
            {"fullName": "ok", "status": "passed", "meta": {}},
            {
                "fullName": 'server.mjs strips a "proof" header for a LAN peer',
                "status": "skipped",
                "meta": {"unverified": "no non-loopback IPv4 interface"},
            },
        ],
    )
    result = _run(path)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("UNVERIFIED: website test ")
    assert "dashboard-processes.test.ts" in lines[0]
    assert "no non-loopback IPv4 interface" in lines[0]
    # The receipt prints these inside JSON string quotes.
    assert '"' not in lines[0] and "\\" not in lines[0]


def test_a_clean_run_reports_nothing(tmp_path: Path) -> None:
    result = _run(_report(tmp_path, [{"fullName": "ok", "status": "passed", "meta": {}}]))
    assert result.returncode == 0
    assert result.stdout == ""


def test_a_missing_or_inconsistent_report_fails_closed(tmp_path: Path) -> None:
    assert _run(tmp_path / "absent.json").returncode != 0
    garbled = tmp_path / "garbled.json"
    garbled.write_text("{not json", encoding="utf-8")
    assert _run(garbled).returncode != 0
    # vitest counted a skip the per-test results do not show: refuse to guess.
    assert (
        _run(_report(tmp_path, [{"fullName": "ok", "status": "passed"}], pending=1)).returncode != 0
    )


def test_the_gate_feeds_website_skips_into_its_receipt() -> None:
    source = VERIFY.read_text(encoding="utf-8")
    assert "--reporter=json" in source
    assert "scripts/vitest_skips.py" in source
    # Its output lands in SKIPPED, which is what the receipt's `skipped` list prints.
    assert (
        "SKIPPED+=(" in source.split("scripts/vitest_skips.py", 1)[1].split("# --- security", 1)[0]
    )


def test_the_lan_checks_say_why_they_skip() -> None:
    source = PROCESSES_TEST.read_text(encoding="utf-8")
    assert "skipIf(LAN" not in source, "a bare skipIf skips without a reason"
    assert "meta.unverified" in source
