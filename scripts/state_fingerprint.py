#!/usr/bin/env python3
"""A hash of the working tree's uncommitted state, so evidence can go stale.

`scripts/verify.sh` records this in the evidence bundle; `.claude/hooks/require-proof-stop.py`
recomputes it and refuses a bundle that no longer matches. That pairing is the whole
mechanism: it turns "the gate passed at some point" into "the gate passed on *this*".

The architecture blueprint's Stop hook took the newest `zones/verified/*.json` by
mtime and trusted it. Run the gate, edit one line, stop -- the bundle is still newest
and still says PASS, about code that no longer exists. `CLAUDE.md` already knew the
shape of this ("if that file's commit is not HEAD, whatever it says is about code
that no longer exists") and only solved half, because the old receipt recorded
`working_tree_dirty` as a boolean and a dirty tree keeps changing afterwards.

ONE implementation, two callers. The gate shells out to the CLI below; the hook
imports `compute`. A second copy of this hashing in bash would drift from this one
silently, and a fingerprint that disagrees with itself fails open every time.

Ignored files are excluded via `--exclude-standard`, which is what lets the gate
write its bundle into the gitignored `zones/` without invalidating the bundle it
just wrote.

Untracked paths are listed NUL-separated (`-z`), because the default listing C-quotes
any name with a non-ASCII byte, a quote or a backslash, and `root / '"\\303\\251.txt"'`
names no file -- every edit to it hashed as the same placeholder (M-270950fd1b).
A symlink is hashed by its target and an untracked directory (a nested repository is
listed as `dir/`) by the files under it, for the same reason (M-fad655515b).
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

# The Stop hook runs this on every stop; a hung git must not hang the session.
GIT_TIMEOUT_SECONDS = 60


class NotAGitRepositoryError(RuntimeError):
    """Raised when there is no git context to fingerprint."""


def _git(root: Path, *args: str) -> bytes:
    # One documented error for every way git can fail to answer: a missing git or
    # cwd is FileNotFoundError, a hang is TimeoutExpired (M-acd17fbc9a, M-7bd64d0e06).
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise NotAGitRepositoryError(f"git could not be run in {root}: {exc}") from exc
    if proc.returncode != 0:
        raise NotAGitRepositoryError(proc.stderr.decode("utf-8", "replace").strip())
    return proc.stdout


def repo_root(start: Path | None = None) -> Path:
    """The git top level containing `start`, defaulting to the current directory."""
    origin = start or Path.cwd()
    out = _git(origin, "rev-parse", "--show-toplevel")
    return Path(out.decode("utf-8").strip())


def compute(root: Path) -> str:
    """SHA-256 over the tracked diff plus every untracked, non-ignored file.

    `git diff HEAD` covers modifications to tracked files, staged or not. It does NOT
    see untracked files, so a fingerprint over the diff alone would let an entire new
    module land after the gate ran and still match.
    """
    digest = hashlib.sha256()
    # --no-ext-diff/--no-textconv: an external diff driver (GIT_EXTERNAL_DIFF,
    # diff.external) or a textconv filter decides what `git diff` prints, and `true`
    # prints nothing -- two different edits then fingerprinted identically, so
    # evidence for one passed as evidence for the other. --binary makes binary
    # changes carry their content, not just "Binary files differ".
    digest.update(_git(root, "diff", _base(root), "--binary", "--no-ext-diff", "--no-textconv"))

    listing = _git(root, "ls-files", "-z", "--others", "--exclude-standard")
    for name in sorted(n for n in listing.split(b"\0") if n):
        digest.update(name)
        _hash_path(digest, root / os.fsdecode(name))

    return digest.hexdigest()


def _base(root: Path) -> str:
    """HEAD, or the empty tree before the first commit, when `diff HEAD` fails
    (M-09c0e74e6c). Asked of git, so a SHA-256 repository gets its own empty tree."""
    try:
        _git(root, "rev-parse", "--verify", "--quiet", "HEAD")
    except NotAGitRepositoryError:
        return _git(root, "hash-object", "-t", "tree", os.devnull).decode("ascii").strip()
    return "HEAD"


def _hash_path(digest: hashlib._Hash, path: Path) -> None:
    """Hash what `path` is: a link's target, a file's bytes, a directory's entries."""
    if path.is_symlink():
        digest.update(b"<symlink>" + os.fsencode(os.readlink(path)))
    elif path.is_dir():
        for child in sorted(path.iterdir()):
            if child.name == ".git":
                continue  # a nested repository's own store, not its content
            digest.update(b"<entry>" + os.fsencode(child.name))
            _hash_path(digest, child)
    elif path.is_file():
        try:
            digest.update(path.read_bytes())
        except OSError:
            # Unreadable to this user: the content is out of reach, but an edit still
            # moves its size or mtime (M-b9035f9d30).
            digest.update(b"<unreadable>" + _stat_marker(path))
    else:
        # Vanished between listing and reading, or a FIFO/socket that reading would
        # block on. Either way the name above is still in the hash.
        digest.update(b"<unreadable>")


def _stat_marker(path: Path) -> bytes:
    try:
        info = path.stat()
    except OSError:
        return b""  # vanished: the name alone is still in the hash
    return f"{info.st_size}:{info.st_mtime_ns}".encode("ascii")


def main() -> int:
    try:
        print(compute(repo_root()))
    except NotAGitRepositoryError as exc:
        print(f"not a git repository: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
