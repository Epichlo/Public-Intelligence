"""Normalise the Tier 0 sweep into `.remediation/ledger.jsonl`.

Phase 0 step 4 of the remediation protocol: every deterministic analyser's output,
loaded into the ledger with `lens: tool` so that no model token is ever spent
rediscovering something a linter already knows.

**The defect/noise split.** Loading all 4,107 ruff findings individually would make
Phase 2's partitioning meaningless -- 2,176 of them are `S101` (assert used), which
in a test file is not a defect but the point of the file. So codes are sorted into
two sets. Defect-shaped codes become one ledger entry each. Everything else becomes
a single aggregate entry per code, carrying the full member list in `members`, so
the finding is recorded and countable but does not drown the partition.

Nothing is dropped. An aggregate entry is still an entry; it just has a count
instead of a line number.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / ".remediation" / "raw"
OUT = REPO / ".remediation" / "ledger.jsonl"
FIXES = REPO / ".remediation" / "fixes.jsonl"
FIX_OUTCOMES = ("fixed", "not_reproduced", "wont_fix")

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b\([AB]")

# --- classification -------------------------------------------------------------
# The nine Phase 1 classes. A tool finding is mapped onto the same vocabulary the
# model lenses use, so Phase 2 partitions one list, not two.
CORRECTNESS, CONTRACT, DEAD = "correctness", "contract", "dead"
STATE, CONCURRENCY, FAILURE = "state", "concurrency", "failure"
SECURITY, TEST_INTEGRITY, CONFIG = "security", "test_integrity", "config"

# ruff codes that get an individual ledger entry, by prefix.
#
# Matching is LONGEST-PREFIX-FIRST, not list order. Written as list order it silently
# mis-sorted: `SLF001` (private member access, 191 findings) matched the bare `S`
# security prefix before reaching `SLF`, and every one of them was filed as a
# high-severity security finding. A prefix table where one key is a prefix of another
# has to be ordered by specificity or it will do that again.
RUFF_DEFECT: list[tuple[str, str]] = [
    ("S101", ""),  # sentinel: excluded below, never promoted
    ("ASYNC", CONCURRENCY),
    ("BLE", FAILURE),
    ("DTZ", CORRECTNESS),
    ("ERA", DEAD),
    ("EXE", CONFIG),
    ("G", FAILURE),
    ("INP", CONFIG),
    ("LOG", FAILURE),
    ("PLC1901", CORRECTNESS),
    ("PLE", CORRECTNESS),
    ("PT0", TEST_INTEGRITY),
    ("PT1", TEST_INTEGRITY),
    ("S", SECURITY),
    ("SLF", CONTRACT),
    ("TRY002", FAILURE),
    ("TRY3", FAILURE),
    ("TRY4", FAILURE),
]

# bandit test ids -> class. B101 is assert-used and is aggregated, not promoted.
BANDIT_CLASS = {
    "B104": SECURITY,
    "B105": SECURITY,
    "B106": SECURITY,
    "B107": SECURITY,
    "B108": SECURITY,
    "B110": FAILURE,
    "B310": SECURITY,
    "B311": SECURITY,
    "B404": SECURITY,
    "B603": SECURITY,
    "B605": SECURITY,
    "B607": SECURITY,
}

# Concrete consequences. The protocol forbids "could cause problems"; each of these
# names what actually breaks, in production, for that rule.
CONSEQUENCE = {
    "ASYNC": "A blocking call inside an async coroutine stalls the whole event loop, so "
    "every other in-flight request on that worker waits on this one syscall.",
    "BLE": "A bare `except Exception` swallows KeyboardInterrupt-adjacent and "
    "programming errors alike, so a genuine bug surfaces as a silent no-op instead "
    "of a traceback.",
    "DTZ": "A naive datetime compares and serialises against tz-aware values as if it "
    "were UTC; heartbeat and expiry maths drift by the host's offset.",
    "ERA": "Commented-out code is read as intent by the next maintainer and is not "
    "covered by any test, so it rots into a false description of behaviour.",
    "EXE": "A shebang on a non-executable file means the documented `./script` "
    "invocation fails while `python script` works, so the runbook is wrong.",
    "G": "A pre-formatted log string defeats structured logging: the aggregator sees "
    "one opaque message and cannot index the fields inside it.",
    "INP": "A file in an implicit namespace package resolves differently under "
    "`python -m` than under pytest's rootdir insertion, so imports work in one and "
    "fail in the other.",
    "LOG": "A misused logging call loses the exception context, so the traceback that "
    "explains the incident is absent from the log the on-call engineer reads.",
    "PLC1901": "A comparison against an empty string treats `None` and `''` "
    "differently from the truthiness check the rest of the code uses.",
    "PLE": "A pylint error-class finding is a genuine defect, not a style preference; "
    "the named construct does not do what the surrounding code assumes.",
    "PT0": "A pytest antipattern here weakens the test: it passes for a reason other "
    "than the behaviour it names.",
    "PT1": "An over-broad `pytest.raises` accepts an exception raised for the wrong "
    "reason, so the test keeps passing after the code it guards breaks.",
    "S": "Flagged by a security rule; if reachable from untrusted input this is "
    "exploitable, and the repo's own security rules require it to fail closed.",
    "SLF": "Reaching into another object's private member couples this code to an "
    "implementation detail that its owner is free to rename without notice.",
    "TRY": "The exception path here loses information or control flow, so a failure "
    "in production is harder to attribute than the code implies.",
}

SEVERITY_BY_CLASS = {
    SECURITY: "high",
    CONCURRENCY: "high",
    FAILURE: "medium",
    CORRECTNESS: "medium",
    CONTRACT: "medium",
    STATE: "medium",
    TEST_INTEGRITY: "medium",
    DEAD: "low",
    CONFIG: "low",
}

# vulture reports the three `__exit__` parameters as unused in every context manager
# in the repo. They are required by the protocol and cannot be removed; reporting
# them is a known false positive of the tool, not a finding.
VULTURE_FP = re.compile(r"unused variable '(exc_type|exc_val|exc_tb|exc_value)'")


def _scan_root() -> str:
    """The directory the Tier 0 sweep ran in, as its own output records it.

    ruff emits absolute paths. Stripping `str(REPO)` -- wherever this build happens
    to run -- left them absolute in any other checkout, so every ruff id changed with
    the path and `apply_fixes` raised KeyError. The scan ran at the repo root, so the
    root is the common directory of the paths it reported, whichever path we are at.
    Those paths are POSIX whatever machine reads them, so `posixpath`: on Windows
    `os.path` is `ntpath`, which answered with backslashes that no path started with,
    and every id changed again (D23).
    """
    data = json.loads((RAW / "ruff-extended.json").read_text(encoding="utf-8"))
    absolute = [item["filename"] for item in data if item["filename"].startswith("/")]
    return posixpath.commonpath(absolute) if absolute else ""


_SCAN_ROOT = _scan_root()


def rel(path: str) -> str:
    """Repo-relative path, whatever form the tool emitted, at any checkout path."""
    if _SCAN_ROOT and path.startswith(_SCAN_ROOT + "/"):
        return path[len(_SCAN_ROOT) + 1 :]
    return path.removeprefix("./")


_BY_SPECIFICITY = sorted(RUFF_DEFECT, key=lambda kv: len(kv[0]), reverse=True)


def ruff_class(code: str) -> str | None:
    for prefix, cls in _BY_SPECIFICITY:
        if code.startswith(prefix):
            return cls or None
    return None


def consequence_for(code: str, fallback: str) -> str:
    for prefix, _ in _BY_SPECIFICITY:
        if code.startswith(prefix) and prefix in CONSEQUENCE:
            return CONSEQUENCE[prefix]
    for prefix, text in sorted(CONSEQUENCE.items(), key=lambda kv: len(kv[0]), reverse=True):
        if code.startswith(prefix):
            return text
    return fallback


class Ledger:
    """Accumulates entries and assigns stable ids."""

    def __init__(self, reverse_edges: dict[str, list[str]]) -> None:
        self.rows: list[dict[str, Any]] = []
        self.reverse = reverse_edges

    def blast(self, path: str) -> int:
        return len(self.reverse.get(path, []))

    def add(self, **kw: Any) -> None:
        # A model finding arrives with its own id, derived from the candidate it was
        # promoted from: two different claims about the same line and class are two
        # findings, which a source|file|line|class hash would merge into one.
        if "id" not in kw:
            basis = f"{kw.get('source')}|{kw.get('file')}|{kw.get('line')}|{kw.get('class')}"
            kw["id"] = "T-" + hashlib.sha256(basis.encode()).hexdigest()[:10]
        kw.setdefault("unit_id", None)
        kw.setdefault("lens", "tool")
        kw.setdefault("confidence", "certain")
        kw.setdefault("state", "open")
        kw.setdefault("repro", "static-only")
        kw.setdefault("blast_radius", self.blast(str(kw.get("file") or "")))
        self.rows.append(kw)

    def write(self) -> None:
        with OUT.open("w", encoding="utf-8") as fh:
            for row in self.rows:
                fh.write(json.dumps(row, sort_keys=True) + "\n")


def load_ruff(led: Ledger) -> dict[str, int]:
    data = json.loads((RAW / "ruff-extended.json").read_text(encoding="utf-8"))
    aggregates: dict[str, list[dict[str, Any]]] = {}
    counts = {"promoted": 0, "aggregated": 0}
    for item in data:
        code = item["code"]
        path = rel(item["filename"])
        cls = ruff_class(code)
        if cls is None or code == "S101":
            aggregates.setdefault(code, []).append(
                {"file": path, "line": item["location"]["row"], "message": item["message"]}
            )
            counts["aggregated"] += 1
            continue
        led.add(
            file=path,
            line=item["location"]["row"],
            snippet=item["message"],
            **{"class": cls},
            severity=SEVERITY_BY_CLASS[cls],
            claim=f"ruff {code}: {item['message']}",
            consequence=consequence_for(code, "Flagged by a deterministic analyser."),
            source="tool:ruff",
            tool_code=code,
        )
        counts["promoted"] += 1
    for code, members in sorted(aggregates.items()):
        led.add(
            file=None,
            line=None,
            snippet=members[0]["message"],
            **{"class": DEAD if code == "PIE790" else CONFIG},
            severity="low",
            claim=f"ruff {code}: {len(members)} occurrences, aggregated",
            consequence=(
                f"{len(members)} occurrences of {code}. Aggregated rather than promoted: "
                "individually these are style or metric findings, but a cluster this size "
                "is itself a signal about the code it sits in."
            ),
            source="tool:ruff",
            tool_code=code,
            aggregate=True,
            member_count=len(members),
            members=members[:200],
            members_truncated=len(members) > 200,
            blast_radius=0,
        )
    return counts


def load_bandit(led: Ledger) -> dict[str, int]:
    results = json.loads((RAW / "bandit.json").read_text(encoding="utf-8"))["results"]
    counts = {"promoted": 0, "aggregated": 0}
    b101: list[dict[str, Any]] = []
    for r in results:
        path = rel(r["filename"])
        if r["test_id"] == "B101":
            b101.append({"file": path, "line": r["line_number"]})
            counts["aggregated"] += 1
            continue
        cls = BANDIT_CLASS.get(r["test_id"], SECURITY)
        sev = "high" if r["issue_severity"] in ("HIGH", "MEDIUM") else "medium"
        led.add(
            file=path,
            line=r["line_number"],
            snippet=r.get("code", "").strip()[:200],
            **{"class": cls},
            severity=sev,
            claim=f"bandit {r['test_id']}: {r['issue_text']}",
            consequence=CONSEQUENCE["S"] if cls == SECURITY else CONSEQUENCE["BLE"],
            source="tool:bandit",
            tool_code=r["test_id"],
            tool_severity=r["issue_severity"],
            tool_confidence=r["issue_confidence"],
            cwe=(r.get("issue_cwe") or {}).get("id"),
        )
        counts["promoted"] += 1
    if b101:
        led.add(
            file=None,
            line=None,
            snippet="assert statement used outside of tests",
            **{"class": TEST_INTEGRITY},
            severity="low",
            claim=f"bandit B101: {len(b101)} assert statements, aggregated",
            consequence=(
                "`assert` is stripped under `python -O`. In a test file that is "
                "irrelevant and expected; in shipped source it silently removes the "
                "check. Aggregated because the overwhelming majority are tests."
            ),
            source="tool:bandit",
            tool_code="B101",
            aggregate=True,
            member_count=len(b101),
            members=b101[:200],
            members_truncated=len(b101) > 200,
            blast_radius=0,
        )
    return counts


def load_mypy(led: Ledger) -> int:
    text = ANSI.sub("", (RAW / "mypy-strict.txt").read_text(encoding="utf-8"))
    n = 0
    for line in text.splitlines():
        m = re.match(r"^(.+?):(\d+): error: (.*?)(?:\s+\[([\w-]+)\])?$", line)
        if not m:
            continue
        path, lineno, msg, code = m.groups()
        led.add(
            file=rel(path),
            line=int(lineno),
            snippet=msg[:200],
            **{"class": CONTRACT},
            severity="medium",
            claim=f"mypy [{code or 'error'}]: {msg}",
            consequence=(
                "A type the checker cannot prove is a type the caller may violate; "
                "under --strict this is an unchecked boundary the gate's own mypy "
                "config does not currently cover."
            ),
            source="tool:mypy-strict",
            tool_code=code or "error",
        )
        n += 1
    return n


def load_vulture(led: Ledger) -> dict[str, int]:
    counts = {"promoted": 0, "known_fp": 0}
    for line in (RAW / "vulture.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(.+?):(\d+): (.+?) \((\d+)% confidence\)$", line)
        if not m:
            continue
        path, lineno, msg, conf = m.groups()
        if VULTURE_FP.search(msg):
            counts["known_fp"] += 1
            continue
        led.add(
            file=rel(path),
            line=int(lineno),
            snippet=msg,
            **{"class": DEAD},
            severity="low",
            claim=f"vulture: {msg}",
            consequence=(
                "Unreferenced code is not exercised by any test and not reached in "
                "production, so it can diverge from the behaviour its name promises "
                "without anything failing."
            ),
            confidence="certain" if conf == "100" else "likely",
            source="tool:vulture",
            tool_code=f"vulture-{conf}",
        )
        counts["promoted"] += 1
    return counts


def load_detect_secrets(led: Ledger) -> int:
    data = json.loads((RAW / "detect-secrets.json").read_text(encoding="utf-8"))
    n = 0
    for path, hits in data["results"].items():
        for hit in hits:
            led.add(
                file=rel(path),
                line=hit["line_number"],
                snippet=f"{hit['type']} (hash {hit['hashed_secret'][:12]})",
                **{"class": SECURITY},
                severity="high",
                claim=f"detect-secrets: {hit['type']} detected",
                consequence=(
                    "Credential material in the tree is credential material in every "
                    "clone, every fork and the reflog. `.claude/rules/security.md` "
                    "requires keys be referenced by path, never by value."
                ),
                # Not `certain`: entropy and keyword detectors fire on test fixtures.
                # These need adjudication, which is exactly what confidence encodes.
                confidence="candidate",
                source="tool:detect-secrets",
                tool_code=hit["type"],
                hashed_secret=hit["hashed_secret"],
            )
            n += 1
    return n


def load_npm_audit(led: Ledger) -> int:
    data = json.loads((RAW / "npm-audit.json").read_text(encoding="utf-8"))
    n = 0
    for name, v in data.get("vulnerabilities", {}).items():
        titles = [x["title"] for x in v.get("via", []) if isinstance(x, dict)]
        led.add(
            file="packages/website/package.json",
            line=None,
            snippet=f"{name} {v.get('range', '')}",
            **{"class": SECURITY},
            severity="high" if v["severity"] in ("high", "critical") else "medium",
            claim=f"npm audit ({v['severity']}): {name} -- {'; '.join(titles) or 'advisory'}",
            consequence=(
                "A known-vulnerable dependency ships in the website bundle or its "
                "build; the advisory describes the reachable failure."
            ),
            source="tool:npm-audit",
            tool_code=name,
            direct=v.get("isDirect", False),
            fix_available=bool(v.get("fixAvailable")),
            # The website is descoped by instruction (see exclusions.md addendum), so
            # these are recorded and parked rather than left looking like open work.
            state="deferred",
            deferred_reason="packages/website is out of Phase 1 scope by instruction",
            blast_radius=0,
        )
        n += 1
    return n


def load_observed(led: Ledger) -> int:
    """Findings made by hand during the audit, not emitted by any analyser.

    `ledger.jsonl` is regenerated from scratch on every build, so a finding appended
    to it directly would vanish on the next run. This is the durable channel for
    anything a tool did not produce.
    """
    path = REPO / ".remediation" / "observed.jsonl"
    if not path.exists():
        return 0
    n = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        led.add(**json.loads(line))
        n += 1
    return n


def load_adjudicated(led: Ledger) -> int:
    """Phase-1 candidates that adjudication confirmed, or that its two passes disputed.

    `adjudicate.resolve()` owns the decision; this only loads its result, so the rule
    for what enters the ledger is written once. Rejections stay in
    `adjudicated.jsonl` with their reasons and never become ledger rows.
    """
    from adjudicate import resolve

    rows, _ = resolve()
    for row in rows:
        led.add(**row)
    return len(rows)


def apply_fixes(led: Ledger) -> int:
    """Phase 2 outcomes from `fixes.jsonl`, applied over the regenerated ledger.

    The ledger is rebuilt from scratch, so a finding marked fixed in it directly would
    reopen on the next build. Each outcome carries its evidence. An outcome naming an
    id the ledger does not have is an error: a typo must not mark nothing as fixed.

    A tool id hashes source|file|line|class, not the rule, so several rules can share
    one id: bandit's B607 and B603 on one call, every ruff aggregate (file and line
    are None), every npm advisory. An outcome for such an id must name the rule it
    resolves in `tool_code`, or it raises -- closing B607 must not close the B603
    that bandit still reports. Rows with the same id and the same code are the same
    rule on the same line, and take one outcome together.
    """
    if not FIXES.exists():
        return 0
    by_id: dict[str, list[dict[str, Any]]] = {}
    for r in led.rows:
        by_id.setdefault(r["id"], []).append(r)
    n = 0
    for line in FIXES.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        fix = json.loads(line)
        if fix["id"] not in by_id:
            raise KeyError(f"fixes.jsonl names {fix['id']}, which is not in the ledger")
        if fix["outcome"] not in FIX_OUTCOMES:
            raise ValueError(f"{fix['id']}: outcome {fix['outcome']!r} not in {FIX_OUTCOMES}")
        rows = by_id[fix["id"]]
        if "tool_code" in fix:
            rows = [r for r in rows if r.get("tool_code") == fix["tool_code"]]
            if not rows:
                raise KeyError(f"{fix['id']} has no row with tool_code {fix['tool_code']!r}")
        elif len({r.get("tool_code") for r in rows}) > 1:
            codes = sorted(str(r.get("tool_code")) for r in rows)
            raise ValueError(f"{fix['id']} spans codes {codes}; the fix must name a tool_code")
        for row in rows:
            row["state"] = fix["outcome"]
            row["fix_evidence"] = fix["evidence"]
        n += 1
    return n


def main() -> None:
    graph = json.loads((REPO / ".remediation" / "graph.json").read_text(encoding="utf-8"))
    led = Ledger(graph.get("reverse_edges", {}))

    ruff = load_ruff(led)
    bandit = load_bandit(led)
    mypy_n = load_mypy(led)
    vulture = load_vulture(led)
    secrets_n = load_detect_secrets(led)
    npm_n = load_npm_audit(led)
    observed_n = load_observed(led)
    adjudicated_n = load_adjudicated(led)
    fixed_n = apply_fixes(led)

    led.write()

    print(f"ruff            promoted={ruff['promoted']:5d}  aggregated={ruff['aggregated']}")
    print(f"bandit          promoted={bandit['promoted']:5d}  aggregated={bandit['aggregated']}")
    print(f"mypy --strict   promoted={mypy_n:5d}")
    print(
        f"vulture         promoted={vulture['promoted']:5d}  known-FP dropped={vulture['known_fp']}"
    )
    print(f"detect-secrets  promoted={secrets_n:5d}  (confidence=candidate)")
    print(f"npm audit       promoted={npm_n:5d}  (state=deferred, website descoped)")
    print(f"observed        promoted={observed_n:5d}  (found by hand, not by a tool)")
    print(f"adjudicated     promoted={adjudicated_n:5d}  (phase-1 candidates, confirmed)")
    print(f"phase-2 outcomes applied={fixed_n:5d}  (fixes.jsonl)")
    print(f"\nledger rows: {len(led.rows)} -> {OUT.relative_to(REPO)}")

    by_sev: dict[str, int] = {}
    by_cls: dict[str, int] = {}
    for r in led.rows:
        by_sev[r["severity"]] = by_sev.get(r["severity"], 0) + 1
        by_cls[r["class"]] = by_cls.get(r["class"], 0) + 1
    print("by severity:", dict(sorted(by_sev.items())))
    print("by class:   ", dict(sorted(by_cls.items())))


if __name__ == "__main__":
    main()
