"""Phase 1's two open queues, closed before the ledger is called complete.

`specs/audit-adjudication.md` step 0.

- **Escalations.** A reader that answered `{"need": path}` is re-dispatched with that
  file attached. A second `need` is recorded by the normal recorder and not retried.
- **Clean-unit resampling.** An empty reply is either a clean file or a reader that
  looked past a defect; only a second read tells them apart. Per group of 50 units,
  3 empty (unit, lens) pairs go to a fresh reader with the identical packet. A group
  FAILS when one of its resamples yields a candidate that adjudication confirms; two
  consecutive failing groups means the net has a hole (NEXT.md rule).

    plan                    queue every escalation and draw the resample (idempotent)
    jobs    followup        job lines for run_dispatch.sh
    outdir  followup        where replies land
    packet  <unit> <lens>   the reader packet, with the requested file if any
    ingest                  replies -> candidates.jsonl, tagged with their origin
    report                  resample group results, once adjudicated
"""

from __future__ import annotations

import itertools
import json
import random
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
REM = REPO / ".remediation"
PLAN = REM / "followup-plan.json"
OUTDIR = REM / "followup-out"
PHASE1_OUT = REM / "phase1-out"
ESCALATED = REM / "escalated.jsonl"

GROUP_SIZE = 50
PER_GROUP = 3
SEED = 20261004


# --- pure functions (tests/test_audit_followup.py) --------------------------------


def choose_resamples(
    units: list[str], empty: list[tuple[str, str]], seed: int = SEED
) -> list[dict[str, Any]]:
    """Seeded draw of PER_GROUP empty pairs from each group of GROUP_SIZE units."""
    index = {u: i for i, u in enumerate(units)}
    groups: dict[int, list[tuple[str, str]]] = {}
    for unit, lens in sorted(empty):
        if unit in index:
            groups.setdefault(index[unit] // GROUP_SIZE, []).append((unit, lens))
    rng = random.Random(seed)
    picks: list[dict[str, Any]] = []
    for g in range(-(-len(units) // GROUP_SIZE)):
        pool = groups.get(g, [])
        for unit, lens in rng.sample(pool, min(PER_GROUP, len(pool))):
            picks.append({"unit": unit, "lens": lens, "kind": "resample", "group": g})
    return picks


def group_results(
    resampled: list[dict[str, Any]], verdicts: dict[str, str], groups: int
) -> dict[int, str]:
    """pass | fail | pending per group. A group with nothing resampled passes."""
    out = dict.fromkeys(range(groups), "pass")
    for cand in resampled:
        v = verdicts.get(cand["id"])
        g = cand["group"]
        if v == "confirmed":
            out[g] = "fail"
        elif v is None and out[g] != "fail":
            out[g] = "pending"
    return out


def has_hole(results: dict[int, str]) -> bool:
    ordered = [results[g] for g in sorted(results)]
    return any(a == b == "fail" for a, b in itertools.pairwise(ordered))


def file_kind(path: str) -> str:
    """notes | docs | tests | code. Notes are agent briefings and historical records."""
    if path.startswith((".agents/", "docs/historical/")):
        return "notes"
    if path.endswith(".md"):
        return "docs"
    if path.startswith("tests/") or "/tests/" in path:
        return "tests"
    return "code"


def reread_pairs(
    empty: list[tuple[str, str]], paths: dict[str, str], already: set[tuple[str, str]]
) -> list[dict[str, Any]]:
    """Every empty code or test pair not already re-read: a second, independent read.

    Resampling found the first read misses at random rather than by lens (2 of 17
    code/test pairs held a confirmed defect a fresh reader saw). Randomness is fixed
    by reading again, not by rewording a lens. Notes are excluded and recorded as a
    known gap: they are records, not running behaviour.
    """
    return [
        {"unit": u, "lens": lens, "kind": "reread"}
        for u, lens in sorted(empty)
        if (u, lens) not in already and file_kind(paths.get(u, "")) in ("code", "tests")
    ]


# --- commands ---------------------------------------------------------------------


def load() -> dict[str, Any]:
    if PLAN.exists():
        return json.loads(PLAN.read_text(encoding="utf-8"))
    return {"seed": SEED, "entries": []}


def save(plan: dict[str, Any]) -> None:
    tmp = PLAN.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    tmp.replace(PLAN)


def _empty_pairs() -> list[tuple[str, str]]:
    out = []
    for reply in PHASE1_OUT.glob("U-*.json"):
        raw = reply.read_text(encoding="utf-8").strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("candidates") == []:
            unit, lens = reply.name.split(".")[:2]
            out.append((unit, lens))
    return out


def cmd_plan() -> int:
    plan = load()
    have = {(e["unit"], e["lens"]) for e in plan["entries"]}
    added = skipped = 0
    for row in (json.loads(x) for x in ESCALATED.read_text(encoding="utf-8").splitlines()):
        reason = row.get("reason", "")
        if not reason.startswith("reader requested") or (row["unit_id"], row["lens"]) in have:
            continue
        path = reason.split("'")[1] if "'" in reason else ""
        entry = {"unit": row["unit_id"], "lens": row["lens"], "kind": "need", "with": path}
        if not (REPO / path).is_file():
            entry["state"] = f"skipped: {path} does not exist"
            skipped += 1
        plan["entries"].append(entry)
        have.add((row["unit_id"], row["lens"]))
        added += 1
    if not any(e["kind"] == "resample" for e in plan["entries"]):
        units = [u["id"] for u in json.loads((REM / "plan.json").read_text())["units"]]
        picks = choose_resamples(units, _empty_pairs(), plan["seed"])
        plan["entries"] += picks
        plan["groups"] = -(-len(units) // GROUP_SIZE)
        added += len(picks)
    save(plan)
    print(json.dumps({"added": added, "skipped": skipped, "entries": len(plan["entries"])}))
    return 0


def cmd_plan_reread() -> int:
    plan = load()
    already = {(e["unit"], e["lens"]) for e in plan["entries"]}
    paths = {u["id"]: u["path"] for u in json.loads((REM / "plan.json").read_text())["units"]}
    picks = reread_pairs(_empty_pairs(), paths, already)
    plan["entries"] += picks
    save(plan)
    print(json.dumps({"added": len(picks), "entries": len(plan["entries"])}))
    return 0


def cmd_jobs() -> int:
    for e in load()["entries"]:
        if "state" not in e:
            print(e["unit"], e["lens"], OUTDIR, "-", "followup.py")
    return 0


def cmd_packet(unit: str, lens: str) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from dispatch import cmd_packet as render

    entry = next((e for e in load()["entries"] if (e["unit"], e["lens"]) == (unit, lens)), None)
    if entry is None:
        print(f"no follow-up entry for {unit}/{lens}", file=sys.stderr)
        return 2
    return int(render(unit, lens, entry.get("with")))


def cmd_ingest() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from record import record_reply

    plan = load()
    phase1 = json.loads((REM / "plan.json").read_text(encoding="utf-8"))
    done = rows = 0
    for e in plan["entries"]:
        reply = OUTDIR / f"{e['unit']}.{e['lens']}.json"
        if "state" in e or not (reply.exists() and reply.stat().st_size):
            continue
        extra = {"followup": e["kind"]}
        if e["kind"] == "resample":
            extra["group"] = e["group"]
        n = record_reply(e["unit"], e["lens"], reply.read_text(encoding="utf-8"), phase1, extra)
        e["state"] = "escalated" if n < 0 else f"recorded {n}"
        rows += max(n, 0)
        done += 1
    save(plan)
    print(json.dumps({"ingested": done, "candidates_written": rows}))
    return 0


def cmd_report() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import adjudicate

    plan = load()
    cands = [c for c in adjudicate.candidates_for("primary") if c.get("followup") == "resample"]
    rows = adjudicate.read_jsonl(adjudicate.VERDICTS)
    latest = adjudicate.outcome([r for r in rows if r.get("pass") == "primary"])
    verdicts = {cid: v["verdict"] for cid, v in latest.items()}
    results = group_results(cands, verdicts, plan.get("groups", 0))
    print(
        json.dumps(
            {"resample_candidates": len(cands), "groups": results, "hole": has_hole(results)},
            indent=1,
        )
    )
    return 0


def main(argv: list[str]) -> int:
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "plan":
        return cmd_plan()
    if cmd == "plan-reread":
        return cmd_plan_reread()
    if cmd == "jobs":
        return cmd_jobs()
    if cmd == "outdir":
        print(OUTDIR)
        return 0
    if cmd == "packet" and len(args) == 2:
        return cmd_packet(*args)
    if cmd == "ingest":
        return cmd_ingest()
    if cmd == "report":
        return cmd_report()
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
