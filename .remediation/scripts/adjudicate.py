"""Adjudication: turn phase-1 candidates into verdicts, and verdicts into the ledger.

`specs/audit-adjudication.md` is the design. The one idea it rests on: a rejected
candidate is never looked at again, so the judge is calibrated against known-real
defects before it runs, its rejections are sampled and re-judged while it runs, and
no verdict is ever inferred for a candidate the judge did not address.

    calib-prepare            rebuild the mutated calibration tree; collect its candidates
    plan    <pass>           cut batches for a pass (calib | primary | second)
    jobs    <pass>           job lines for run_dispatch.sh, one per unanswered batch
    outdir  <pass>           where that pass's replies land
    packet  <batch> <pass>   the full adjudicator packet on stdout
    ingest  <pass>           replies -> verdict rows; malformed replies escalated whole
    stats                    reconciliation, calibration score, second-opinion agreement

Like `dispatch.py`, the orchestrator never reads a packet or a reply. The shell
renders, dispatches and files; this script reads the big files so no agent has to.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
REM = REPO / ".remediation"
ADJ = REM / "adjudication"
CANDIDATES = REM / "candidates.jsonl"
VERDICTS = REM / "adjudicated.jsonl"
CALIB_CANDIDATES = ADJ / "calib-candidates.jsonl"
CALIB_VERDICTS = ADJ / "calib-verdicts.jsonl"
ESCALATED = ADJ / "escalated.jsonl"
CALIB_KEY = REM / "calibration-key.json"
CALIB_OUT = REM / "calibration-out"
CALIB_ROOT = Path(os.environ.get("PI_CALIB_ROOT", str(Path.home() / ".pi-calibration")))
PREFIX = REM / "packets" / "adjudicate-prefix.txt"
LENSES = REM / "packets" / "lenses"

PASSES = ("calib", "primary", "second")
VERDICT_KINDS = ("confirmed", "rejected", "duplicate", "need")
SEVERITIES = ("high", "medium", "low")
# Terminal for reconciliation: a candidate with one of these needs nothing more.
TERMINAL = ("confirmed", "rejected", "duplicate", "stale", "unresolved")

MAX_BATCH = 20
STALE_WINDOW = 3
# Fixed and recorded, so the second-opinion sample is reproducible and nobody --
# including the orchestrator -- picks which verdicts get checked.
SEED = 20261003
# Every rejection, not a sample. The 10% sample overturned 23% of rejections against
# a 10% limit (adjudication.md). Rewording the prefix would be a guess and would need
# recalibrating; a second independent verdict on each rejection is a measurement.
SECOND_REJECTED_RATE = 1.0
SECOND_CONFIRMED_RATE = 0.05
CALIB_THRESHOLD = 18
CALIB_WINDOW = 3

# A rejection must point at code. A line reference or a backticked identifier is the
# cheapest test of that which a generic "unlikely" cannot pass.
CITES_CODE = re.compile(r"\b(?:lines?|L)\s*\d+|`[^`]+`", re.IGNORECASE)


class ReplyError(ValueError):
    """A reply that cannot be recorded as given. It is escalated, never patched."""


class IncompleteReplyError(ReplyError):
    """A well-formed reply that skipped some candidates.

    The verdicts it DID give are real and are recorded; only the skipped candidates
    go back for another look. Discarding answered verdicts protects nothing -- it
    once turned one consistently skipped candidate into twenty unresolved ones.
    """

    def __init__(self, verdicts: list[dict[str, Any]], missing: list[str]) -> None:
        super().__init__(f"no verdict for {', '.join(missing)}")
        self.verdicts = verdicts
        self.missing = missing


# --- pure functions (tested in tests/test_audit_adjudication.py) ------------------


def candidate_id(row: dict[str, Any]) -> str:
    basis = f"{row.get('unit_id')}|{row.get('lens')}|{row.get('line')}|{row.get('claim')}"
    return "C-" + hashlib.sha256(basis.encode()).hexdigest()[:10]


def is_stale(row: dict[str, Any], src: list[str]) -> bool:
    """True when the candidate's snippet is no longer near the line it was reported at.

    Only a positive absence counts. A candidate with no snippet, or no line, is left
    for the model: missing evidence is not evidence that the code moved.
    """
    snippet = (row.get("snippet") or "").strip()
    line = row.get("line")
    if not snippet or not isinstance(line, int):
        return False
    lo = max(1, line - STALE_WINDOW)
    hi = min(len(src), line + STALE_WINDOW)
    return not any(snippet in src[i - 1].strip() for i in range(lo, hi + 1))


def build_batches(
    rows: list[dict[str, Any]], prefix: str, max_n: int = MAX_BATCH, start: int = 1
) -> list[dict[str, Any]]:
    """Per-file, line-ordered batches of at most `max_n` candidate ids."""
    by_path: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_path[row["path"]].append(row)
    batches: list[dict[str, Any]] = []
    n = start
    for path in sorted(by_path):
        group = sorted(by_path[path], key=lambda r: (r.get("line") or 0, r["id"]))
        for i in range(0, len(group), max_n):
            batches.append(
                {
                    "id": f"{prefix}-{n:04d}",
                    "path": path,
                    "candidates": [r["id"] for r in group[i : i + max_n]],
                }
            )
            n += 1
    return batches


def _strip_fence(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    return raw


def parse_reply(raw: str, expected: list[str]) -> list[dict[str, Any]]:
    """Validate one adjudicator reply against the ids it was given. All or nothing."""
    try:
        payload: Any = json.loads(_strip_fence(raw))
    except json.JSONDecodeError as exc:
        raise ReplyError(f"unparseable JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("verdicts"), list):
        raise ReplyError("no 'verdicts' list in reply")

    want = set(expected)
    seen: dict[str, dict[str, Any]] = {}
    for item in payload["verdicts"]:
        if not isinstance(item, dict):
            raise ReplyError("a verdict is not an object")
        cid = item.get("id")
        if cid not in want:
            raise ReplyError(f"verdict for unknown id {cid!r}")
        if cid in seen:
            raise ReplyError(f"two verdicts for {cid}")
        kind = item.get("verdict")
        if kind not in VERDICT_KINDS:
            raise ReplyError(f"{cid}: verdict {kind!r} is not one of {VERDICT_KINDS}")
        reason = str(item.get("reason") or "").strip()
        out: dict[str, Any] = {"id": cid, "verdict": kind, "reason": reason}
        if kind == "confirmed":
            if item.get("severity") not in SEVERITIES:
                raise ReplyError(f"{cid}: confirmed without a severity in {SEVERITIES}")
            if not reason:
                raise ReplyError(f"{cid}: confirmed without a reason")
            out["severity"] = item["severity"]
        elif kind == "rejected":
            if not CITES_CODE.search(reason):
                raise ReplyError(f"{cid}: rejection does not cite code: {reason!r}")
        elif kind == "duplicate":
            target = item.get("duplicate_of")
            if target not in want or target == cid:
                raise ReplyError(f"{cid}: duplicate_of {target!r} is not another candidate")
            out["duplicate_of"] = target
        elif kind == "need":
            if not str(item.get("need") or "").strip():
                raise ReplyError(f"{cid}: need without a path")
            out["need"] = str(item["need"]).strip()
        seen[cid] = out

    missing = [cid for cid in expected if cid not in seen]
    if missing:
        # A duplicate pointing at a skipped candidate has nothing to attach to.
        if any(v.get("duplicate_of") in missing for v in seen.values()):
            raise ReplyError(
                f"duplicate_of points at a skipped candidate; no verdict for {missing}"
            )
        raise IncompleteReplyError([seen[c] for c in expected if c in seen], missing)
    return [seen[cid] for cid in expected]


def ingest_replies(
    outdir: Path, plan: dict[str, Any], pass_name: str, done_batches: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read every answered, not-yet-ingested batch. Returns (verdict rows, escalations)."""
    rows: list[dict[str, Any]] = []
    escalations: list[dict[str, Any]] = []
    for batch in plan["batches"]:
        if batch["id"] in done_batches:
            continue
        reply = outdir / f"{batch['id']}.{pass_name}.json"
        if not (reply.exists() and reply.stat().st_size):
            continue
        raw = reply.read_text(encoding="utf-8")
        try:
            verdicts = parse_reply(raw, batch["candidates"])
        except IncompleteReplyError as exc:
            rows.extend(dict(v, batch=batch["id"], **{"pass": pass_name}) for v in exc.verdicts)
            escalations.append(
                {
                    "batch": batch["id"],
                    "pass": pass_name,
                    "reason": str(exc),
                    "missing": exc.missing,
                    "raw": raw[:2000],
                }
            )
            continue
        except ReplyError as exc:
            escalations.append(
                {"batch": batch["id"], "pass": pass_name, "reason": str(exc), "raw": raw[:2000]}
            )
            continue
        for v in verdicts:
            rows.append(dict(v, batch=batch["id"], **{"pass": pass_name}))
    return rows, escalations


def to_ledger_row(
    cand: dict[str, Any], verdict: dict[str, Any], disputed: bool, unresolved: bool = False
) -> dict[str, Any]:
    """One ledger row. `disputed` and `unresolved` are states, not reasons to drop."""
    lens = cand["lens"]
    state = "unresolved" if unresolved else "disputed" if disputed else "open"
    return {
        "id": "M-" + hashlib.sha256(cand["id"].encode()).hexdigest()[:10],
        "candidate_id": cand["id"],
        "unit_id": cand.get("unit_id"),
        "lens": lens,
        "class": lens,
        "source": f"model:{lens}",
        "file": cand["path"],
        "line": cand.get("line"),
        "claim": cand.get("claim"),
        "consequence": cand.get("consequence"),
        "snippet": cand.get("snippet"),
        # An unresolved question has no judged severity; medium keeps it in Phase 2's
        # view without claiming the judge rated it.
        "severity": verdict.get("severity") or "medium",
        "confidence": "adjudicated" if state == "open" else state,
        "state": state,
        "repro": "static-only",
        "adjudication": verdict.get("reason", ""),
    }


# --- files ------------------------------------------------------------------------


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


def plan_path(pass_name: str) -> Path:
    return ADJ / f"{pass_name}-plan.json"


def out_dir(pass_name: str) -> Path:
    return ADJ / f"{pass_name}-out"


def load_plan(pass_name: str) -> dict[str, Any]:
    path = plan_path(pass_name)
    if not path.exists():
        return {"pass": pass_name, "batches": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save_plan(pass_name: str, plan: dict[str, Any]) -> None:
    ADJ.mkdir(parents=True, exist_ok=True)
    tmp = plan_path(pass_name).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    tmp.replace(plan_path(pass_name))


def candidates_for(pass_name: str) -> list[dict[str, Any]]:
    src = CALIB_CANDIDATES if pass_name == "calib" else CANDIDATES
    rows = read_jsonl(src)
    for row in rows:
        row["id"] = candidate_id(row)
    return rows


def verdicts_file(pass_name: str) -> Path:
    return CALIB_VERDICTS if pass_name == "calib" else VERDICTS


def src_root(pass_name: str) -> Path:
    return CALIB_ROOT if pass_name == "calib" else REPO


def changed_since_baseline() -> set[str]:
    """Paths whose content differs between `remediation/baseline` and HEAD.

    Only these can hold a stale claim. A snippet missing from an UNCHANGED file means
    the reader paraphrased it, not that the code moved -- and settling that as stale
    would file a possibly-real defect where nobody looks again.
    """
    import subprocess

    out = subprocess.run(
        ["git", "diff", "--name-only", "remediation/baseline", "HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return {line for line in out.splitlines() if line}


def source_lines(root: Path, path: str) -> list[str] | None:
    try:
        return (root / path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


# --- commands ---------------------------------------------------------------------


def cmd_calib_prepare() -> int:
    """Rebuild the mutated tree from the key, and collect calibration candidates.

    The tree is rebuilt from `original`/`mutated` rather than re-running the injector,
    which would draw a fresh random seed and a different set of defects.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from record import rows_from_reply

    key = json.loads(CALIB_KEY.read_text(encoding="utf-8"))
    if CALIB_ROOT.exists():
        shutil.rmtree(CALIB_ROOT)
    for d in key["defects"]:
        dst = CALIB_ROOT / d["path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        lines = (REPO / d["path"]).read_text(encoding="utf-8").splitlines()
        if lines[d["line"] - 1] != d["original"]:
            print(
                f"{d['id']}: HEAD no longer has the original line; cannot rebuild", file=sys.stderr
            )
            return 1
        lines[d["line"] - 1] = d["mutated"]
        dst.write_text("\n".join(lines) + "\n", encoding="utf-8")

    plan = json.loads((REM / "plan.json").read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    bad = 0
    for reply in sorted(CALIB_OUT.glob("U-*.json")):
        unit_id, lens = reply.name.split(".")[:2]
        got = rows_from_reply(unit_id, lens, reply.read_text(encoding="utf-8"), plan)
        if isinstance(got, str):
            bad += 1
            continue
        rows.extend(got)
    ADJ.mkdir(parents=True, exist_ok=True)
    CALIB_CANDIDATES.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    print(
        json.dumps(
            {"files_rebuilt": len(key["defects"]), "candidates": len(rows), "unusable_replies": bad}
        )
    )
    return 0


def _settled_ids(pass_name: str) -> set[str]:
    return {r["id"] for r in read_jsonl(verdicts_file(pass_name)) if r.get("pass") == pass_name}


# Pre-monorepo prefixes. Historical docs in the tree still name files this way; the
# three components moved under packages/ on 2026-08-04 (CLAUDE.md).
LEGACY_PREFIXES = {
    "Node/": "packages/node/",
    "Scheduler/": "packages/scheduler/",
    "website/": "packages/website/",
}


SOURCE_ROOTS = ("packages/scheduler/src/", "packages/node/src/", "packages/shared/src/")


def resolve_need_path(path: str, exists: Any) -> str | None:
    """The repository path a `need` request means, or None if there is no such file."""
    path = path.strip().removeprefix("./")
    if exists(path):
        return path
    for old, new in LEGACY_PREFIXES.items():
        if path.startswith(old) and exists(new + path[len(old) :]):
            return new + path[len(old) :]
    # Import-style paths, relative to a package's source root: `scheduler/core/x.py`.
    # Never resolved by file name alone -- that maps node's config.py onto the
    # scheduler's, and the wrong file is worse than an open question.
    for root in SOURCE_ROOTS:
        if exists(root + path.removeprefix("src/")):
            return root + path.removeprefix("src/")
    return None


def select_followups(
    plan: dict[str, Any],
    verdicts: dict[str, dict[str, Any]],
    escalated_batches: set[str],
    exists: Any,
) -> tuple[list[str], dict[str, list[str]], list[dict[str, Any]]]:
    """Which candidates get one more look, and which are settled as `unresolved`.

    Returns (retry ids, {needed path: ids}, unresolved verdict rows).

    - A candidate whose only batch was escalated gets one retry. Twice malformed, it
      is unresolved -- never silently dropped.
    - A `need` verdict gets one second look with the requested file attached. A
      second `need`, or a request for a file that does not exist, is unresolved.

    `unresolved` is not a rejection. It enters the ledger, visible to Phase 2: a
    question the judge could not answer from what it was given is still open.
    """
    # Everything is decided from each candidate's LATEST batch, and from whether that
    # batch actually produced its verdict. A batch that is planned but unanswered is
    # pending work: treating "a second look was planned" as "a second look happened"
    # once filed 103 calibration candidates as unresolved while 32 batches were still
    # waiting on a session limit.
    last: dict[str, dict[str, Any]] = {}
    escalations: Counter[str] = Counter()
    for b in plan["batches"]:
        for cid in b["candidates"]:
            last[cid] = b
            escalations[cid] += b["id"] in escalated_batches

    retry: list[str] = []
    needs: dict[str, list[str]] = defaultdict(list)
    unresolved: list[dict[str, Any]] = []

    def settle(cid: str, reason: str) -> None:
        unresolved.append({"id": cid, "verdict": "unresolved", "reason": reason})

    for cid, b in last.items():
        v = verdicts.get(cid)
        if v is not None and v.get("batch") is None and v["verdict"] in TERMINAL:
            continue  # settled by the bookkeeping itself (stale, unresolved): final
        answered = v is not None and v.get("batch") == b["id"]
        if b["id"] in escalated_batches and not answered:
            if escalations[cid] >= 2:
                settle(cid, "adjudicator reply malformed twice")
            elif b.get("with"):
                needs[b["with"]].append(cid)
            else:
                retry.append(cid)
            continue
        if not answered:
            continue  # its latest batch has not answered yet
        if v["verdict"] != "need":
            continue
        asked = str(v.get("need", "")).strip().removeprefix("./")
        why = v.get("reason", "")
        resolved = resolve_need_path(asked, exists)
        if b.get("with"):
            settle(cid, f"still needs {asked} after a second look with {b['with']}: {why}")
        elif resolved is None:
            settle(cid, f"asked for {asked}, which does not exist: {why}")
        else:
            needs[resolved].append(cid)
    return retry, dict(needs), unresolved


def cmd_plan(pass_name: str) -> int:
    plan = load_plan(pass_name)
    planned = {cid for b in plan["batches"] for cid in b["candidates"]}
    cands = candidates_for(pass_name)
    by_id = {c["id"]: c for c in cands}
    prefix = {"calib": "K", "primary": "P", "second": "S"}[pass_name]

    retry: list[str] = []
    needs: dict[str, list[str]] = {}
    unresolved: list[dict[str, Any]] = []
    # Follow-ups apply to every pass. A second opinion that answers `need` is not
    # agreement with the first verdict; it gets the same second look as anything else.
    latest = outcome(
        [r for r in read_jsonl(verdicts_file(pass_name)) if r.get("pass") == pass_name]
    )
    escalated = {e["batch"] for e in read_jsonl(ESCALATED) if e.get("pass") == pass_name}
    retry, needs, unresolved = select_followups(
        plan, latest, escalated, lambda p: (REPO / p).is_file()
    )
    if pass_name == "second":
        pool = _second_opinion_pool(by_id)
    else:
        pool = [c for c in cands if c["id"] not in planned and c["id"] not in latest]
    pool += [by_id[cid] for cid in retry if cid in by_id]
    for row in unresolved:
        row.update(batch=None, **{"pass": pass_name})

    # Stale claims are settled here, deterministically, and never reach a model.
    stale: list[dict[str, Any]] = []
    live: list[dict[str, Any]] = []
    cache: dict[str, list[str] | None] = {}
    root = src_root(pass_name)
    changed = changed_since_baseline() if pass_name == "primary" else set()
    for c in pool:
        if c["path"] not in cache:
            cache[c["path"]] = source_lines(root, c["path"])
        src = cache[c["path"]]
        if src is None or (c["path"] in changed and is_stale(c, src)):
            why = (
                "file no longer exists"
                if src is None
                else (f"snippet not within +-{STALE_WINDOW} of line {c.get('line')} in the tree")
            )
            stale.append(
                {"id": c["id"], "verdict": "stale", "reason": why, "batch": None, "pass": pass_name}
            )
        else:
            live.append(c)

    new = build_batches(live, prefix, start=len(plan["batches"]) + 1)
    for path in sorted(needs):
        group = [by_id[cid] for cid in needs[path] if cid in by_id]
        extra = build_batches(group, prefix, start=len(plan["batches"]) + len(new) + 1)
        for b in extra:
            b["with"] = path
        new += extra
    plan["batches"].extend(new)
    save_plan(pass_name, plan)
    append_jsonl(verdicts_file(pass_name), stale + unresolved)
    print(
        json.dumps(
            {
                "pass": pass_name,
                "new_batches": len(new),
                "candidates": len(live),
                "retried": len(retry),
                "need_second_looks": sum(len(v) for v in needs.values()),
                "unresolved": len(unresolved),
                "stale": len(stale),
                "batches_total": len(plan["batches"]),
            }
        )
    )
    return 0


def second_opinion_ids(primary: list[dict[str, Any]], already: set[str]) -> list[str]:
    """Every rejection and every high confirmation, plus a seeded sample of the rest."""
    rng = random.Random(SEED)
    rates = {"rejected": SECOND_REJECTED_RATE, "confirmed": SECOND_CONFIRMED_RATE}
    pool: list[str] = []
    for r in sorted(outcome(primary).values(), key=lambda r: r["id"]):
        # One draw per row, always, before any filtering: the sample must not depend
        # on what an earlier `plan second` already took, or re-planning changes it.
        draw = rng.random()
        if r["id"] in already:
            continue
        high = r["verdict"] == "confirmed" and r.get("severity") == "high"
        if high or draw < rates.get(r["verdict"], 0.0):
            pool.append(r["id"])
    return pool


def _second_opinion_pool(by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    primary = [r for r in read_jsonl(VERDICTS) if r.get("pass") == "primary"]
    already = _settled_ids("second") | {
        cid for b in load_plan("second")["batches"] for cid in b["candidates"]
    }
    return [by_id[cid] for cid in second_opinion_ids(primary, already) if cid in by_id]


def _done_batches(pass_name: str) -> set[str]:
    done = {
        r["batch"]
        for r in read_jsonl(verdicts_file(pass_name))
        if r.get("pass") == pass_name and r.get("batch")
    }
    done |= {e["batch"] for e in read_jsonl(ESCALATED) if e.get("pass") == pass_name}
    return done


def cmd_jobs(pass_name: str) -> int:
    root = src_root(pass_name) if pass_name == "calib" else "-"
    done = _done_batches(pass_name)
    for b in load_plan(pass_name)["batches"]:
        if b["id"] not in done:
            print(b["id"], pass_name, out_dir(pass_name), root, "adjudicate.py")
    return 0


def _with_block(path: str | None, pass_name: str) -> list[str]:
    """The file an earlier look asked for, for a candidate's second look."""
    if not path:
        return []
    src = source_lines(src_root(pass_name), path) or source_lines(REPO, path) or []
    return [
        "--- SECOND LOOK ---",
        f"An earlier adjudicator could not decide these candidates without {path}.",
        "It is included below. Answer `need` again only if a DIFFERENT file is required.",
        "",
        f"--- ADDITIONAL FILE: {path} ---",
        "\n".join(f"{i:>6}  {line}" for i, line in enumerate(src, 1)),
        "",
    ]


def cmd_packet(batch_id: str, pass_name: str) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from dispatch import context_block

    batch = next((b for b in load_plan(pass_name)["batches"] if b["id"] == batch_id), None)
    if batch is None:
        print(f"no such batch: {batch_id} in {pass_name}", file=sys.stderr)
        return 2
    by_id = {c["id"]: c for c in candidates_for(pass_name)}
    cands = [by_id[cid] for cid in batch["candidates"]]
    src = source_lines(src_root(pass_name), batch["path"])
    if src is None:
        print(f"cannot read {batch['path']}", file=sys.stderr)
        return 2

    lenses = sorted({c["lens"] for c in cands})
    lens_text = [
        (LENSES / f"lens-{lens}.txt").read_text(encoding="utf-8").rstrip("\n") for lens in lenses
    ]
    shown = [
        {
            k: c.get(k)
            for k in ("id", "lens", "line", "claim", "consequence", "snippet", "confidence")
        }
        for c in cands
    ]
    print(
        "\n".join(
            [
                PREFIX.read_text(encoding="utf-8").rstrip("\n"),
                "",
                "--- LENS DEFINITIONS (what each reader was looking for) ---",
                "\n\n".join(lens_text),
                "",
                "--- CONTEXT ---",
                f"file: {batch['path']}  (the WHOLE file is shown below)",
                context_block(batch["path"]),
                "",
                "--- SOURCE ---",
                "\n".join(f"{i:>6}  {line}" for i, line in enumerate(src, 1)),
                "",
                *_with_block(batch.get("with"), pass_name),
                f"--- CANDIDATES ({len(shown)}) ---",
                "\n".join(json.dumps(s) for s in shown),
            ]
        )
    )
    return 0


def cmd_ingest(pass_name: str) -> int:
    rows, esc = ingest_replies(
        out_dir(pass_name), load_plan(pass_name), pass_name, _done_batches(pass_name)
    )
    append_jsonl(verdicts_file(pass_name), rows)
    append_jsonl(ESCALATED, esc)
    print(
        json.dumps(
            {
                "pass": pass_name,
                "verdicts": len(rows),
                "batches_escalated": len(esc),
                "by_verdict": dict(Counter(r["verdict"] for r in rows)),
            }
        )
    )
    return 0


def outcome(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Latest verdict per id for one pass. A re-adjudication supersedes."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        out[r["id"]] = r
    return out


def calib_score() -> dict[str, Any]:
    key = json.loads(CALIB_KEY.read_text(encoding="utf-8"))
    cands = {c["id"]: c for c in candidates_for("calib")}
    verdicts = outcome([r for r in read_jsonl(CALIB_VERDICTS) if r.get("pass") == "calib"])
    table = []
    for d in key["defects"]:
        near = [
            c
            for c in cands.values()
            if c["path"] == d["path"]
            and isinstance(c.get("line"), int)
            and abs(c["line"] - d["line"]) <= CALIB_WINDOW
        ]
        judged = [verdicts[c["id"]]["verdict"] for c in near if c["id"] in verdicts]
        table.append(
            {
                "id": d["id"],
                "class": d["class"],
                "candidates_near": len(near),
                "judged": len(judged),
                "confirmed": judged.count("confirmed"),
                "kept": "confirmed" in judged,
                "verdicts": dict(Counter(judged)),
            }
        )
    unjudged = sum(1 for c in cands if c not in verdicts)
    return {
        "kept": sum(t["kept"] for t in table),
        "of": len(table),
        "threshold": CALIB_THRESHOLD,
        "unjudged_candidates": unjudged,
        "table": table,
    }


def resolve() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Final ledger rows from primary + second verdicts, and the agreement figures."""
    return resolve_rows({c["id"]: c for c in candidates_for("primary")}, read_jsonl(VERDICTS))


def resolve_rows(
    cands: dict[str, dict[str, Any]], rows: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The rule for what enters the ledger, as a pure function so it can be tested.

    Upheld or unchallenged confirmation -> open. Any disagreement, or a second judge
    that could not decide on a rejection -> disputed. Unresolved -> unresolved.
    An upheld rejection is the only verdict that keeps a candidate out.
    """
    first = outcome([r for r in rows if r.get("pass") == "primary"])
    second = outcome([r for r in rows if r.get("pass") == "second"])

    agree: Counter[str] = Counter()
    ledger: dict[str, dict[str, Any]] = {}
    for cid, v in first.items():
        s = second.get(cid)
        if s is not None and s["verdict"] in ("confirmed", "rejected"):
            bucket = (
                f"{v['verdict']}-{v.get('severity')}"
                if v["verdict"] == "confirmed"
                else v["verdict"]
            )
            agree[f"{bucket}:sampled"] += 1
            agree[f"{bucket}:overturned"] += int(s["verdict"] != v["verdict"])
        if cid not in cands:
            continue
        if v["verdict"] == "confirmed":
            disputed = s is not None and s["verdict"] == "rejected"
            ledger[cid] = to_ledger_row(cands[cid], v, disputed)
        elif v["verdict"] == "rejected" and s is not None and s["verdict"] == "confirmed":
            ledger[cid] = to_ledger_row(cands[cid], s, disputed=True)
        elif v["verdict"] == "rejected" and s is not None and s["verdict"] == "unresolved":
            # A second judge that could not decide has not agreed with the rejection.
            ledger[cid] = to_ledger_row(cands[cid], s, disputed=True)
        elif v["verdict"] == "unresolved":
            ledger[cid] = to_ledger_row(cands[cid], v, disputed=False, unresolved=True)

    for cid, v in first.items():
        if v["verdict"] == "duplicate" and v.get("duplicate_of") in ledger:
            ledger[v["duplicate_of"]].setdefault("also_flagged_by", []).append(cid)
    return list(ledger.values()), dict(agree)


def cmd_stats() -> int:
    cands = candidates_for("primary")
    first = outcome([r for r in read_jsonl(VERDICTS) if r.get("pass") == "primary"])
    escalated = {
        cid
        for e in read_jsonl(ESCALATED)
        if e.get("pass") == "primary"
        for b in load_plan("primary")["batches"]
        if b["id"] == e["batch"]
        for cid in b["candidates"]
    }
    by_verdict = Counter(first[c["id"]]["verdict"] for c in cands if c["id"] in first)
    unaccounted = sum(1 for c in cands if c["id"] not in first and c["id"] not in escalated)
    ledger, agree = resolve()
    print(
        json.dumps(
            {
                "candidates": len(cands),
                "primary_verdicts": dict(by_verdict),
                "escalated_candidates": len(escalated),
                "need": by_verdict.get("need", 0),
                "unaccounted": unaccounted,
                "ledger_rows": len(ledger),
                "ledger_by_state": dict(Counter(r["state"] for r in ledger)),
                "second_opinion": agree,
                "calibration": {k: v for k, v in calib_score().items() if k != "table"},
            },
            indent=1,
        )
    )
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "calib-prepare":
        return cmd_calib_prepare()
    if cmd == "stats":
        return cmd_stats()
    if cmd == "calib-score":
        print(json.dumps(calib_score(), indent=1))
        return 0
    if cmd in ("plan", "jobs", "outdir", "ingest") and len(args) == 1 and args[0] in PASSES:
        if cmd == "outdir":
            print(out_dir(args[0]))
            return 0
        return {"plan": cmd_plan, "jobs": cmd_jobs, "ingest": cmd_ingest}[cmd](args[0])
    if cmd == "packet" and len(args) == 2 and args[1] in PASSES:
        return cmd_packet(*args)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
