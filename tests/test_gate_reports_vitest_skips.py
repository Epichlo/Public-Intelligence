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
import re
import subprocess
import sys
from pathlib import Path

from posix_shell import bash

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


def _refused(result: subprocess.CompletedProcess[str], why: str) -> None:
    """The script's own refusal, not any non-zero exit.

    A bare `returncode != 0` passed before vitest_skips.py existed, because
    `python missing.py` exits 2. Assert the script's exit code and its message, so
    this fails against a tree without the fix.
    """
    assert result.returncode == 1, (result.returncode, result.stderr)
    assert result.stdout == ""
    assert result.stderr.startswith("vitest_skips: cannot read "), result.stderr
    assert why in result.stderr, result.stderr


def test_a_missing_or_inconsistent_report_fails_closed(tmp_path: Path) -> None:
    _refused(_run(tmp_path / "absent.json"), "No such file")
    garbled = tmp_path / "garbled.json"
    garbled.write_text("{not json", encoding="utf-8")
    _refused(_run(garbled), "Expecting property name")
    # vitest counted a skip the per-test results do not show: refuse to guess.
    _refused(
        _run(_report(tmp_path, [{"fullName": "ok", "status": "passed"}], pending=1)),
        "report counts 1 skipped tests but lists 0",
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


def _gate_functions() -> str:
    """The summary helpers verify.sh defines, cut out so they can run on their own."""
    source = VERIFY.read_text(encoding="utf-8")
    start, end = "# >>> gate summary helpers", "# <<< gate summary helpers"
    assert start in source and end in source, "verify.sh lost its summary helpers"
    return source.split(start, 1)[1].split(end, 1)[0]


def _bash(script: str) -> str:
    result = subprocess.run(
        [bash(), "-c", _gate_functions() + script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_a_step_with_skipped_tests_is_not_a_plain_pass() -> None:
    # VERIFY.md: a check you could not run is UNVERIFIED, never PASS. The step whose
    # tests skipped says so in the receipt, not just in `skipped`.
    out = _bash(
        'RECEIPT_STEPS=(\'{"step":"ruff check","result":"pass"}\' '
        '\'{"step":"website tests","result":"pass"}\')\n'
        'mark_step_unverified "website tests" 2\n'
        'printf "%s\\n" "${RECEIPT_STEPS[@]}"\n'
    )
    assert out.splitlines() == [
        '{"step":"ruff check","result":"pass"}',
        '{"step":"website tests","result":"pass (2 UNVERIFIED)"}',
    ]
    # A failed step stays FAIL, and no skips means nothing changes.
    out = _bash(
        'RECEIPT_STEPS=(\'{"step":"website tests","result":"FAIL"}\')\n'
        'mark_step_unverified "website tests" 3\n'
        'printf "%s\\n" "${RECEIPT_STEPS[@]}"\n'
    )
    assert out.splitlines() == ['{"step":"website tests","result":"FAIL"}']
    out = _bash(
        'RECEIPT_STEPS=(\'{"step":"website tests","result":"pass"}\')\n'
        'mark_step_unverified "website tests" 0\n'
        'printf "%s\\n" "${RECEIPT_STEPS[@]}"\n'
    )
    assert out.splitlines() == ['{"step":"website tests","result":"pass"}']


def test_the_summary_says_pass_with_n_unverified_and_lists_them() -> None:
    out = _bash(
        "PASSED=(a b c)\n"
        "SKIPPED=('UNVERIFIED: website test x > lan peer' 'shellcheck')\n"
        "print_pass_summary abcdef0123 false\n"
    )
    plain = re.sub(r"\x1b\[[0-9;]*m", "", out)
    first = plain.splitlines()[0]
    assert first.startswith("PASS with 2 UNVERIFIED"), plain
    assert "commit abcdef01" in first
    assert "UNVERIFIED: website test x > lan peer" in plain
    assert "- shellcheck" in plain
    # With nothing skipped it is a plain PASS.
    out = _bash("PASSED=(a)\nSKIPPED=()\nprint_pass_summary abcdef0123 false\n")
    plain = re.sub(r"\x1b\[[0-9;]*m", "", out)
    assert plain.splitlines()[0].startswith("PASS  1 checks"), plain
    assert "UNVERIFIED" not in plain


def test_the_gate_marks_the_website_step_and_keeps_the_verdict_pass() -> None:
    source = VERIFY.read_text(encoding="utf-8")
    after = source.split("scripts/vitest_skips.py", 1)[1].split("# --- security", 1)[0]
    assert 'mark_step_unverified "website tests"' in after
    assert "print_pass_summary" in source.split("# --- summary", 1)[1]
    # The receipt's verdict stays "pass": the Stop hook's contract (D14).
    assert 'VERDICT="pass"' in source


def test_the_fail_summary_also_lists_what_did_not_run() -> None:
    # A FAIL does not excuse hiding the UNVERIFIED checks: they print on both paths.
    out = _bash(
        "PASSED=(a b)\nFAILED=(c)\n"
        "SKIPPED=('UNVERIFIED: install.sh (real, throwaway copy): no package index reachable')\n"
        "print_fail_summary\n"
    )
    plain = re.sub(r"\x1b\[[0-9;]*m", "", out)
    assert plain.splitlines()[0].startswith("FAIL  1 of 3 checks failed"), plain
    assert "- c" in plain
    assert "1 check(s) DID NOT RUN" in plain
    assert "- UNVERIFIED: install.sh (real, throwaway copy)" in plain
    out = _bash("PASSED=(a)\nFAILED=(c)\nSKIPPED=()\nprint_fail_summary\n")
    assert "UNVERIFIED" not in out
    assert "print_fail_summary" in VERIFY.read_text(encoding="utf-8").split("# --- summary", 1)[1]
