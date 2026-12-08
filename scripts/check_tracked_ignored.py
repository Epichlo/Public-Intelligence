"""Fail if git tracks a file that the repository's own ignore rules exclude.

The gate skips ignored paths it trusts are not source -- `.claude/worktrees/` most
of all. A file force-added there would be tracked and shipped while escaping the
lint. `git ls-files -ci --exclude-standard` lists exactly such files; this exits 1
if it lists any, and 1 if git cannot answer (no answer is not "none").

Git is the trusted, config-scrubbed one from `state_fingerprint.py` (D14), so a
`git` first on PATH cannot report a clean index.

    check_tracked_ignored.py [ROOT]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from state_fingerprint import OWN_ROOT, GitError, _git, repo_root


def tracked_ignored(root: Path) -> list[str]:
    """Tracked paths under `root` that its ignore rules exclude."""
    out = _git(root, "ls-files", "-z", "--cached", "--ignored", "--exclude-standard")
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        print("usage: check_tracked_ignored.py [ROOT]", file=sys.stderr)
        return 2
    try:
        root = repo_root(Path(argv[0]).resolve() if argv else OWN_ROOT)
        paths = tracked_ignored(root)
    except GitError as exc:
        print(f"git could not answer: {exc}", file=sys.stderr)
        return 1
    if paths:
        print("tracked files that .gitignore excludes (git rm --cached them, or unignore):")
        for path in paths:
            print(f"  {path}")
        return 1
    print("no tracked file is ignored")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
