"""Score the calibration run against the key, and report in `calibration.md`.

This script reads `calibration-key.json`. The agent does not -- that separation is
the whole point of writing the key to disk rather than holding it in context.

A defect counts as CAUGHT when some lens reported a candidate within
`LINE_TOLERANCE` lines of the injected line, in the file it was injected into. Class
agreement is recorded but not required: the nine passes all run over every file, so a
`test_integrity` mutation surfaced by the `correctness` pass is still a defect the
pipeline found. What is being measured is recall of the pipeline, not the tidiness of
its labelling.

The false-positive count is NOT a defect count. Every candidate outside the key is
either a real pre-existing defect in this repository or noise, and only adjudication
can tell those apart -- the calibration files are real source, not synthetic. It is
reported as a rate for calibration purposes and nothing more.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
REM = REPO / ".remediation"
KEY = REM / "calibration-key.json"
OUTDIR = REM / "calibration-out"
REPORT = REM / "calibration.md"

LINE_TOLERANCE = 3
THRESHOLD = 18  # of 20. Raised from the protocol's 16: the reader is Opus, not Haiku.

OUT_RE = re.compile(r"^(?P<unit>U-\d+)\.(?P<lens>\w+)\.json$")


def load_replies() -> list[dict]:
    replies = []
    for path in sorted(OUTDIR.glob("*.json")):
        m = OUT_RE.match(path.name)
        if not m:
            continue
        raw = path.read_text(encoding="utf-8").strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            replies.append({"unit": m["unit"], "lens": m["lens"], "malformed": True})
            continue
        replies.append(
            {
                "unit": m["unit"],
                "lens": m["lens"],
                "candidates": payload.get("candidates", []) if isinstance(payload, dict) else [],
                "need": payload.get("need") if isinstance(payload, dict) else None,
            }
        )
    return replies


def expected_dispatches(defects: list[dict]) -> int:
    plan = json.loads((REM / "plan.json").read_text(encoding="utf-8"))
    return len({d["unit_id"] for d in defects}) * len(plan["lenses"])


def main() -> int:
    key = json.loads(KEY.read_text(encoding="utf-8"))
    defects = key["defects"]
    replies = load_replies()

    # A partial run is not a low score, it is an absent measurement. The first
    # calibration attempt lost 161 of 180 dispatches to a session limit; scoring the
    # surviving 19 produced "3/20 FAIL", which reads as a verdict on the design and
    # is in fact a verdict on the rate limiter. Refuse rather than mislead.
    expected = expected_dispatches(defects)
    if len(replies) < expected:
        print(
            f"INCOMPLETE: {len(replies)}/{expected} dispatches have replies. "
            f"No verdict. Re-run calibrate_run.sh until it reports {expected}/{expected}."
        )
        failed = list(OUTDIR.glob("*.failed"))
        if failed:
            print(f"({len(failed)} dispatches recorded a hard failure -- inspect .failed files)")
        return 3

    by_unit: dict[str, list[dict]] = {}
    for r in replies:
        by_unit.setdefault(r["unit"], []).append(r)

    results = []
    for d in defects:
        hits = []
        for r in by_unit.get(d["unit_id"], []):
            for c in r.get("candidates", []):
                line = c.get("line")
                if isinstance(line, int) and abs(line - d["line"]) <= LINE_TOLERANCE:
                    hits.append(
                        {
                            "lens": r["lens"],
                            "line": line,
                            "confidence": c.get("confidence"),
                            "claim": (c.get("claim") or "")[:150],
                        }
                    )
        results.append(
            {
                "id": d["id"],
                "class": d["class"],
                "path": d["path"],
                "line": d["line"],
                "why": d["why"],
                "caught": bool(hits),
                "hits": hits,
                "same_lens": any(h["lens"] == d["class"] for h in hits),
            }
        )

    caught = [r for r in results if r["caught"]]
    missed = [r for r in results if not r["caught"]]
    total_cands = sum(len(r.get("candidates", [])) for r in replies)
    malformed = [r for r in replies if r.get("malformed")]
    needs = [r for r in replies if r.get("need")]
    key_lines = {(d["path"], d["line"]) for d in defects}
    unplanted = 0
    for r in replies:
        unit_paths = {d["path"] for d in defects if d["unit_id"] == r["unit"]}
        for c in r.get("candidates", []):
            if not any(
                (p, c.get("line")) in key_lines
                or any(
                    abs((c.get("line") or -999) - kl) <= LINE_TOLERANCE
                    for (kp, kl) in key_lines
                    if kp == p
                )
                for p in unit_paths
            ):
                unplanted += 1

    by_class = Counter(r["class"] for r in caught)
    missed_class = Counter(r["class"] for r in missed)

    lines = [
        "# Calibration",
        "",
        f"**{len(caught)} of {len(defects)} injected defects caught.** "
        f"Threshold {THRESHOLD}/{len(defects)} — "
        f"**{'PASS' if len(caught) >= THRESHOLD else 'FAIL'}**.",
        "",
        f"- Reader: Opus, one lens per pass, whole-file units, {len(replies)} dispatches.",
        "- Threshold raised from the protocol's 16/20 because the reader is Opus, not Haiku.",
        f"- A defect counts as caught when any lens flagged a line within "
        f"±{LINE_TOLERANCE} of the injection, in the right file.",
        f"- {sum(1 for r in results if r['same_lens'])} of {len(caught)} caught were "
        f"flagged by the lens matching the defect's own class; the rest by another lens.",
        "",
        "## Result by class",
        "",
        "| class | caught | missed |",
        "|---|---:|---:|",
    ]
    for cls in sorted({d["class"] for d in defects}):
        lines.append(f"| {cls} | {by_class.get(cls, 0)} | {missed_class.get(cls, 0)} |")

    lines += ["", "## Misses", ""]
    if not missed:
        lines.append("None.")
    for r in missed:
        lines.append(f"- **{r['id']}** ({r['class']}) `{r['path']}:{r['line']}` — {r['why']}")

    lines += [
        "",
        "## Catches",
        "",
    ]
    for r in caught:
        best = max(
            r["hits"], key=lambda h: {"high": 3, "medium": 2, "low": 1}.get(h["confidence"], 0)
        )
        lines.append(
            f"- **{r['id']}** ({r['class']}) `{r['path']}:{r['line']}` — "
            f"found by `{best['lens']}` at line {best['line']}, "
            f"confidence {best['confidence']}"
        )

    lines += [
        "",
        "## Run health",
        "",
        f"- dispatches with a reply: {len(replies)}",
        f"- malformed (unparseable JSON): {len(malformed)}",
        f"- workers that asked for another file (`need`): {len(needs)}",
        f"- total candidates returned: {total_cands}",
        f"- candidates not matching an injected site: {unplanted}",
        "",
        "The last number is **not** a false-positive count. The calibration files are "
        "real source, so a candidate outside the key is either a genuine pre-existing "
        "defect in this repository or noise, and only adjudication separates them. "
        "The smoke dispatch alone surfaced an unbounded allocation in "
        "`quantization.py` that no one planted.",
        "",
        "## What this does and does not establish",
        "",
        "The orchestrator wrote the injector, so it is not blind to the *catalogue* of "
        "mutation kinds. It is blind to the *selection*: the seed comes from "
        "`os.urandom`, sites are shuffled, and the injector prints only per-class "
        "counts and the set of touched files — never a line, never a file/class "
        "pairing. The key is read by this script and never by the agent.",
        "",
        "That is weaker than a key written by an independent party. It is stronger "
        "than self-scoring. Stated here rather than glossed.",
        "",
    ]

    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    verdict = "PASS" if len(caught) >= THRESHOLD else "FAIL"
    print(f"{len(caught)}/{len(defects)} caught — {verdict} (threshold {THRESHOLD})")
    print(f"replies {len(replies)}, malformed {len(malformed)}, candidates {total_cands}")
    if missed:
        print("missed:", ", ".join(f"{r['id']}({r['class']})" for r in missed))
    print(f"report -> {REPORT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
