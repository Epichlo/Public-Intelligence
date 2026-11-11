#!/usr/bin/env python3
"""Stop: refuse to end a session that changed code without machine-checked evidence.

This is the deterministic half of `CLAUDE.md`'s "claims about tests, CI, or behaviour
require output from **this session**". The instruction is followed most of the time.
This is followed every time, because it is an OS process rather than a request.

The contract:

* Nothing changed -> allow. A session that answered a question has nothing to prove,
  and a Stop hook that always blocks is a loop (see the blueprint's caveats).
* Code changed -> require `zones/verified/latest.verified.json` with `verdict: pass`,
  whose `commit` and `state_fingerprint` match the tree right now.
* Anything it cannot judge -> BLOCK and say why: a git timeout, a git error, a
  fingerprint it cannot compute (or a bundle recording `unknown`), any exception.
  These used to allow, so a hung git waved through a session that changed code.
  `stop_hook_active` still short-circuits the second attempt, so this cannot loop.
* "No repository" is one of those. The hook's root is the repository it sits in,
  taken from this file's own path -- never the cwd, never GIT_* -- so a missing or
  unreadable `.git` there means the repository was moved or hidden, not absent. Finding
  the root from the cwd let `GIT_DIR=/nonexistent`, `GIT_CEILING_DIRECTORIES`, a cwd
  outside the repo, or `.git` moved aside each read as "nothing to check".

The only allows left: malformed stdin, `stop_hook_active`, nothing changed, and a
matching passing bundle. The whole run shares one deadline (HOOK_DEADLINE_SECONDS),
below the runtime's own timeout in .claude/settings.json, so a hang blocks in time.

Signalling is `{"decision": "block", "reason": ...}` on stdout with exit 0. Note the
absence of `hookSpecificOutput`: its `hookEventName` enum excludes Stop, so attaching
it makes the runtime discard the whole payload -- the block silently becomes an allow,
which is the worst failure available to this file because it still looks like it works.
"""

import json
import os
import sys
import time
from pathlib import Path

# .claude/hooks/<this file> -> the repository root. Resolved from this file, never
# from the working directory or the environment.
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

# Every git call goes through this module's `_git`, so the hook and the gate run the
# same git (TRUSTED_GIT_DIRS, never PATH) under the same isolated config.
import state_fingerprint  # noqa: E402
from state_fingerprint import CLEAN_FINGERPRINT, GitError, compute  # noqa: E402

# Total budget for every git call in one run. settings.json gives the runtime a
# larger timeout, so the hook's own block lands before the runtime kills it.
HOOK_DEADLINE_SECONDS = 30

BUNDLE = Path("zones") / "verified" / "latest.verified.json"


def _block(reason: str) -> int:
    print(json.dumps({"decision": "block", "reason": reason}))
    return 0


def _git_out(root: Path, deadline: float, *args: str) -> str:
    """git's answer, or GitError. A failure used to return "", which read as clean."""
    out = state_fingerprint._git(root, *args, deadline=deadline)
    return out.decode("utf-8", "replace").strip()


def _own_root(deadline: float) -> Path:
    """The repository this hook guards, or GitError saying why it cannot be trusted."""
    root = REPO_ROOT
    claimed = os.environ.get("CLAUDE_PROJECT_DIR")
    if claimed and Path(claimed).resolve() != root:
        raise GitError(
            f"CLAUDE_PROJECT_DIR is {claimed}, but this hook belongs to {root}; "
            "it will not judge one repository on behalf of another"
        )
    if not (root / ".git").exists():
        raise GitError(
            f"{root} holds this hook but has no .git; the repository was moved, "
            "deleted or hidden, which is not the same as there being nothing to check"
        )
    top = Path(_git_out(root, deadline, "rev-parse", "--show-toplevel")).resolve()
    if top != root:
        raise GitError(f"git places {root} inside {top}, not at its own top level")
    return root


def _session_changed_code(root: Path, session_id: str, current: str, deadline: float) -> bool:
    """Dirty tree, or HEAD moved past this session's SessionStart baseline.

    "Dirty" is the fingerprint, `current`, differing from a clean tree's -- not
    `git status`, whose answer bends to status.showUntrackedFiles, an fsmonitor, the
    untracked cache, local excludes and assume-unchanged bits. One definition of
    changed, shared with the gate, means the two cannot disagree about it.

    The baseline is what stops `git commit` laundering the work: commit and the tree
    is clean again, so a dirty-tree test alone would wave it through. A missing
    baseline (hook installed mid-session) falls back to the dirty-tree signal rather
    than blocking, because an enforcement gap is not evidence of wrongdoing.
    """
    if current != CLEAN_FINGERPRINT:
        return True

    if not session_id:
        return False

    baseline_file = root / "zones" / "claimed" / f"session-{session_id}.json"
    try:
        baseline = json.loads(baseline_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False

    recorded = baseline.get("head")
    return bool(recorded) and recorded != _git_out(root, deadline, "rev-parse", "HEAD")


def _unexpected(exc: BaseException) -> int:
    # A guard that crashed has not checked anything, so it cannot allow the stop.
    return _block(
        f"The Stop hook failed unexpectedly ({type(exc).__name__}: {exc}), so the "
        "evidence was not checked. Report the work as UNVERIFIED, or fix the hook."
    )


def _judge(root: Path, payload: dict[str, object], deadline: float) -> int:
    try:
        current = compute(root, deadline)
    except GitError as exc:
        return _block(
            f"The Stop hook could not fingerprint the tree ({exc}), so it cannot tell "
            "whether this session changed code or match evidence to it. Fix git and "
            "stop again, or report the work as UNVERIFIED."
        )
    session_id = str(payload.get("session_id") or "")
    if not _session_changed_code(root, session_id, current, deadline):
        return 0

    bundle_path = root / BUNDLE
    try:
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _block(
            f"No usable {BUNDLE.as_posix()} exists, but this session changed code. "
            "Run ./scripts/verify.sh and let it write the evidence -- a summary of "
            "what you believe the tests do is not evidence. If the gate cannot run "
            "here, say so explicitly instead of reporting success."
        )

    if bundle.get("verdict") != "pass":
        failed = [
            step.get("step", "?")
            for step in bundle.get("steps", [])
            if step.get("result") != "pass"
        ]
        return _block(
            f"The last gate run FAILED: {', '.join(failed) or 'see the bundle'}. "
            "Fix it and re-run ./scripts/verify.sh, or report the failure plainly. "
            "Do not describe a failing gate as passing."
        )

    recorded = bundle.get("state_fingerprint")
    if not isinstance(recorded, str) or recorded in ("", "unknown"):
        return _block(
            f"The evidence bundle's state_fingerprint is {recorded!r}: the gate "
            "could not fingerprint the tree, so the bundle cannot be matched to "
            "it. Fix scripts/state_fingerprint.py and re-run ./scripts/verify.sh."
        )

    head = _git_out(root, deadline, "rev-parse", "HEAD")
    if bundle.get("commit") != head or recorded != current:
        return _block(
            "The evidence bundle is stale -- the tree has changed since the gate "
            "ran, so it describes code that no longer exists. Re-run "
            "./scripts/verify.sh."
        )

    skipped = bundle.get("skipped") or []
    if skipped:
        print(
            f"note: the passing run skipped {', '.join(skipped)}; "
            "this PASS is weaker than a CI PASS.",
            file=sys.stderr,
        )

    return 0


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    # Unparseable input is no basis to block.
    except Exception:
        return 0

    if not isinstance(payload, dict) or payload.get("stop_hook_active"):
        return 0

    deadline = time.monotonic() + HOOK_DEADLINE_SECONDS
    try:
        root = _own_root(deadline)
    except GitError as exc:
        return _block(
            f"The Stop hook could not ask git about this tree ({exc}), so it cannot tell "
            "whether this session changed code. Fix git and stop again, or report the "
            "work as UNVERIFIED."
        )
    except Exception as exc:
        return _unexpected(exc)

    try:
        return _judge(root, payload, deadline)
    except GitError as exc:
        return _block(
            f"The Stop hook could not read git state ({exc}), so it cannot check the "
            "evidence. Fix git and stop again, or report the work as UNVERIFIED."
        )
    except Exception as exc:
        return _unexpected(exc)


if __name__ == "__main__":
    sys.exit(main())
