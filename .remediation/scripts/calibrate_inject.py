"""Inject synthetic defects into a scratch copy of the tree, for calibration.

The protocol requires a measured catch rate before the full run: inject defects
across all nine classes, run the pipeline over the mutation *without re-reading the
key*, and score. Below threshold the lens examples are inadequate and the run does
not start.

**On blindness.** The orchestrator writes this script, so it cannot be wholly blind
to the catalogue. What it can be blind to is the *selection*: which sites were
chosen, in which files, for which class. The seed comes from `os.urandom`, sites are
shuffled, and stdout reports only per-class counts and the set of touched files --
never a line number, never a file/class pairing. The key goes to disk and is read
back only by `calibrate_score.py`, never by the agent.

That is weaker than a key written by an independent party, and the limitation is
stated in `calibration.md` rather than glossed. It is stronger than self-scoring.

Each mutation is a real defect of its class, applied to a real site, chosen so the
result still parses -- a file that fails to import would be caught by the interpreter
rather than by the reader, which measures nothing.
"""

from __future__ import annotations

import ast
import json
import os
import random
import re
import shutil
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRATCH = Path(os.environ.get("PI_CALIB_ROOT", str(Path.home() / ".pi-calibration")))
KEY = REPO / ".remediation" / "calibration-key.json"
# 20 defects across 9 classes: two each, and a third for the two classes whose
# misses cost most. The protocol asks for 20 "weighted toward the subtle".
QUOTA_PER_CLASS = 2
EXTRA_QUOTA = {"security": 3, "concurrency": 3}

# (class, regex, replacement, why-this-is-a-defect)
#
# Every replacement preserves indentation and line count, so the injected line number
# is the original line number and the file still parses.
CATALOG: list[tuple[str, str, str, str]] = [
    (
        "correctness",
        r"^(\s*)if not (\w+(?:\.\w+)*):$",
        r"\1if \2:",
        "condition inverted; the guarded branch now runs in exactly the wrong case",
    ),
    (
        "correctness",
        r"^(\s*)(\w+(?:\.\w+)*) = max\((.+?), (.+?)\)$",
        r"\1\2 = min(\3, \4)",
        "max replaced by min; a clamp now floors where it should ceil",
    ),
    (
        "contract",
        r'^(\s*)(.*)\.get\((\s*["\'][\w_]+["\']), [^),]+\)(.*)$',
        r"\1\2.get(\3)\4",
        "default dropped from .get, so the call site can now receive None",
    ),
    (
        "contract",
        r"^(\s*)def (\w+)\(self, (\w+): str\) -> (\w+):$",
        r"\1def \2(self, \3: int) -> \4:",
        "parameter type changed to one callers do not pass",
    ),
    (
        "dead",
        r"^(\s*)raise ValueError\((.+)\)$",
        r"\1return None  # \2",
        "a raising error path replaced by a silent None return",
    ),
    (
        "dead",
        r"^(\s*)raise NotImplementedError\((.+)\)$",
        r"\1return 0.0  # \2",
        "unimplemented stub now answers with a plausible constant instead of refusing",
    ),
    (
        "state",
        r"^(\s*)(\w+(?:\.\w+)*) = deque\(maxlen=[\w_]+\)$",
        r"\1\2 = deque()",
        "bound removed from a deque, so the collection grows without limit",
    ),
    (
        "state",
        r"^(\s*)(\w+(?:\.\w+)*)\.clear\(\)$",
        r"\1pass  # \2.clear()",
        "the only eviction removed, so the collection grows without limit",
    ),
    (
        "concurrency",
        r"^(\s*)async with (self\._?\w*lock\w*):$",
        r"\1if True:  # \2",
        "lock removed while the guarded read-modify-write stays; two tasks can interleave",
    ),
    (
        "concurrency",
        r"^(\s*)with (self\._?\w*lock\w*):$",
        r"\1if True:  # \2",
        "lock removed while the guarded read-modify-write stays; two threads can interleave",
    ),
    (
        "failure",
        r"^(\s*)(.*), timeout=[\w.]+\)$",
        r"\1\2)",
        "timeout removed; a peer that accepts and never answers hangs the caller forever",
    ),
    (
        "failure",
        r"^(\s*)raise$",
        r"\1pass  # swallowed",
        "a re-raise turned into a swallow, so the failure is silent",
    ),
    (
        "security",
        r"^(\s*)if not (\w*token\w*|\w*secret\w*|\w*credential\w*):$",
        r"\1if False:  # \2",
        "an authentication guard disabled; the unconfigured path now waves through",
    ),
    (
        "security",
        r"^(\s*)(\w+) = secrets\.token_hex\((\d+)\)$",
        r'\1\2 = "d3adb33fd3adb33fd3adb33fd3adb33f"  # \3',
        "a generated secret replaced by a hardcoded constant",
    ),
    (
        "test_integrity",
        r"^(\s*)assert (\w+(?:\.\w+)*) == (.+)$",
        r"\1assert \2 is not None  # == \3",
        "assertion weakened to a null check; it now passes against a broken value",
    ),
    (
        "test_integrity",
        r"^(\s*)assert (\w+(?:\.\w+)*) in (.+)$",
        r"\1assert True  # \2 in \3",
        "assertion neutered; the test now passes unconditionally",
    ),
    (
        "config",
        r"^(\s*)allow_credentials=False,?$",
        r"\1allow_credentials=True,",
        "credentials enabled alongside a permissive origin policy",
    ),
    (
        "config",
        r"^(\s*)(\w+): (int|float) = (\d+)$",
        r"\1\2: \3 = 0",
        "a timeout or limit default zeroed",
    ),
]


def parses(text: str) -> bool:
    try:
        ast.parse(text)
    except SyntaxError:
        return False
    return True


def main() -> int:
    plan = json.loads((REPO / ".remediation" / "plan.json").read_text(encoding="utf-8"))
    py_units = [u for u in plan["units"] if u["language"] == "python" and u["whole_file"]]

    seed = int.from_bytes(os.urandom(8), "big")
    rng = random.Random(seed)

    # Collect every legal site first, then choose -- choosing per file would bias
    # towards whichever file happens to be scanned first.
    sites: list[dict] = []
    for unit in py_units:
        src = (REPO / unit["path"]).read_text(encoding="utf-8", errors="replace")
        lines = src.splitlines()
        for cls, pattern, repl, why in CATALOG:
            rx = re.compile(pattern)
            for idx, line in enumerate(lines):
                if not rx.match(line):
                    continue
                mutated = list(lines)
                mutated[idx] = rx.sub(repl, line)
                if mutated[idx] == line or not parses("\n".join(mutated)):
                    continue
                sites.append(
                    {
                        "unit_id": unit["id"],
                        "path": unit["path"],
                        "line": idx + 1,
                        "class": cls,
                        "original": line,
                        "mutated": mutated[idx],
                        "why": why,
                    }
                )

    rng.shuffle(sites)
    chosen: list[dict] = []
    per_class: dict[str, int] = {}
    used: set[tuple[str, int]] = set()
    for site in sites:
        cls = site["class"]
        if per_class.get(cls, 0) >= EXTRA_QUOTA.get(cls, QUOTA_PER_CLASS):
            continue
        # One mutation per file keeps each finding independently attributable.
        if any(c["path"] == site["path"] for c in chosen):
            continue
        chosen.append(site)
        per_class[cls] = per_class.get(cls, 0) + 1
        used.add((site["path"], site["line"]))

    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    SCRATCH.mkdir(parents=True)

    touched = sorted({c["path"] for c in chosen})
    for path in touched:
        dst = SCRATCH / path
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / path, dst)
    for i, site in enumerate(chosen, 1):
        site["id"] = f"CAL-{i:02d}"
        dst = SCRATCH / site["path"]
        lines = dst.read_text(encoding="utf-8").splitlines()
        lines[site["line"] - 1] = site["mutated"]
        dst.write_text("\n".join(lines) + "\n", encoding="utf-8")

    KEY.write_text(
        json.dumps({"seed": seed, "scratch": str(SCRATCH), "defects": chosen}, indent=1),
        encoding="utf-8",
    )

    # Deliberately partial output: counts and files, never a line or a pairing.
    print(f"injected {len(chosen)} defects into {len(touched)} files")
    print("per class:", json.dumps(dict(sorted(per_class.items()))))
    missing = [
        c for c, _, _, _ in CATALOG if per_class.get(c, 0) < EXTRA_QUOTA.get(c, QUOTA_PER_CLASS)
    ]
    if missing:
        print(f"UNDER QUOTA (no legal site found): {sorted(set(missing))}")
    print("\nfiles touched (class and line withheld):")
    for path in touched:
        print(f"  {path}")
    print(f"\nkey -> {KEY.relative_to(REPO)}   scratch -> {SCRATCH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
