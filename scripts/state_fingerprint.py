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

Ignored files are excluded by `.gitignore` files only (`--exclude-per-directory`),
which is what lets the gate write its bundle into the gitignored `zones/` without
invalidating the bundle it just wrote. Not `--exclude-standard`: that also honours
`.git/info/exclude` and `core.excludesFile`, which are local, unreviewable, and hid a
new module from both the gate and the Stop hook.

git itself is chosen and configured here, not by the caller (D14). It is resolved from
TRUSTED_GIT_DIRS, never PATH, so a `git` prepended to PATH cannot answer for it, and
every call runs without system or global config and with fsmonitor and the untracked
cache off, so neither a HOME `.gitconfig` nor a monitor answering "nothing changed"
decides what is dirty. Index bits that tell git not to look at a file
(assume-unchanged, skip-worktree) are read and those files hashed from disk.

Untracked paths are listed NUL-separated (`-z`), because the default listing C-quotes
any name with a non-ASCII byte, a quote or a backslash, and `root / '"\\303\\251.txt"'`
names no file -- every edit to it hashed as the same placeholder (M-270950fd1b).
A symlink is hashed by its target and an untracked directory (a nested repository is
listed as `dir/`) by the files under it, for the same reason (M-fad655515b).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# The Stop hook runs this on every stop; a hung git must not hang the session. This is
# the cap on ONE call; a caller with an overall budget also passes `deadline`.
GIT_TIMEOUT_SECONDS = 60

# The repository this file belongs to: the CLI's default root, never the cwd.
OWN_ROOT = Path(__file__).resolve().parents[1]

# Where git may come from, in order. PATH is caller-controlled, so it is never asked.
# The Windows entries are Git for Windows' fixed install locations.
TRUSTED_GIT_DIRS: tuple[str, ...] = (
    "/usr/bin",
    "/opt/homebrew/bin",
    "/usr/local/bin",
    r"C:\Program Files\Git\cmd",
    r"C:\Program Files\Git\bin",
)

# Settings that would otherwise come from repository config and change what git
# reports as dirty. `-c` outranks every config file.
_GIT_OVERRIDES = (
    "-c",
    "status.showUntrackedFiles=all",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.untrackedCache=false",
)

# Git for Windows sets `core.autocrlf=true` in its SYSTEM config, which is dropped
# above on purpose. Without it a CRLF checkout of LF blobs reads as modified in every
# file git rehashes, and the Stop hook blocked sessions that changed nothing (D23).
# So on Windows the fingerprint supplies that default itself. It only normalises
# CRLF to LF for the comparison, a blob stored with CRLF is left alone, and
# .gitattributes (`*.sh eol=lf`) still wins. Elsewhere nothing is added.
IS_WINDOWS = sys.platform == "win32"
_WINDOWS_OVERRIDES = ("-c", "core.autocrlf=true")


def _overrides() -> tuple[str, ...]:
    return _GIT_OVERRIDES + (_WINDOWS_OVERRIDES if IS_WINDOWS else ())


# compute() of a tree with nothing to hash: no diff against HEAD, no untracked file,
# no file git was told not to look at. The Stop hook's "nothing changed".
CLEAN_FINGERPRINT = hashlib.sha256().hexdigest()


class GitError(RuntimeError):
    """git could not answer: missing, hung, or failed. Says nothing about the tree."""


class GitTimeoutError(GitError):
    """git did not answer within GIT_TIMEOUT_SECONDS or before the caller's deadline."""


class NotAGitRepositoryError(GitError):
    """git says there is no repository here.

    The Stop hook no longer allows on this: it lives inside the repository it guards,
    so "no repository" there means the repository was moved, hidden or spoofed.
    """


def git_executable() -> str:
    """The git to run: the first in TRUSTED_GIT_DIRS. The hook and the gate share it."""
    found = shutil.which("git", path=os.pathsep.join(TRUSTED_GIT_DIRS))
    if found is None:
        raise GitError(
            "no git in the trusted directories "
            + ", ".join(TRUSTED_GIT_DIRS)
            + "; PATH is not consulted"
        )
    return found


def _scrubbed_env(empty_home: str) -> dict[str, str]:
    # GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE, GIT_CEILING_DIRECTORIES, GIT_EXTERNAL_DIFF
    # ... each lets the caller's environment choose which tree git describes. The root
    # is passed explicitly; nothing else may move it.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    # No system or global config: a HOME .gitconfig or ~/.config/git/ignore must not
    # decide what is dirty. HOME is emptied too, for gits older than GIT_CONFIG_GLOBAL.
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["HOME"] = empty_home
    env["XDG_CONFIG_HOME"] = empty_home
    # git's messages are translated; the "not a git repository" test reads one.
    env["LC_ALL"] = "C"
    return env


# Windows has no process groups. taskkill ships in System32; a fixed path, like
# TRUSTED_GIT_DIRS, because PATH is the caller's.
_TASKKILL = r"C:\Windows\System32\taskkill.exe"


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill git and everything it started. `Popen.kill` reaches only the direct child,
    and a wrapper's `sleep` (or git's own helpers) outlived it holding the tree open."""
    if IS_WINDOWS:
        # `os.killpg` does not exist there, and the old fallback to `Popen.kill` left
        # the children running (D23). `/T` ends the tree, `/F` without asking.
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                [_TASKKILL, "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        proc.kill()  # if taskkill could not run; harmless once the process is gone
    elif sys.platform != "win32":  # spelled out so mypy narrows os.killpg
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
    else:
        proc.kill()
    proc.wait()
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()


def _git(root: Path, *args: str, deadline: float | None = None) -> bytes:
    # A missing cwd is no repository; a missing git, a hang (M-7bd64d0e06) or any
    # other refusal is a GitError the caller must not read as "nothing to check".
    cmd = " ".join(args)
    if not root.is_dir():
        raise NotAGitRepositoryError(f"{root} is not a directory")
    timeout = float(GIT_TIMEOUT_SECONDS)
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
        if timeout <= 0:
            raise GitTimeoutError(f"git {cmd} timed out: the deadline passed before it ran")
    git = git_executable()
    with tempfile.TemporaryDirectory(prefix="pi-git-home-") as empty_home:
        try:
            proc = subprocess.Popen(
                [git, *_overrides(), *args],
                cwd=str(root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=_scrubbed_env(empty_home),
                start_new_session=True,  # its own process group, so a timeout kills it all
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise GitError(f"git could not be run in {root}: {exc}") from exc
        try:
            out, err_bytes = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _kill_tree(proc)
            raise GitTimeoutError(f"git {cmd} timed out after {timeout:.0f}s in {root}") from exc
    if proc.returncode != 0:
        err = err_bytes.decode("utf-8", "replace").strip()
        if "not a git repository" in err.lower():
            raise NotAGitRepositoryError(err)
        raise GitError(err or f"git {cmd} exited {proc.returncode} in {root}")
    return out


def repo_root(start: Path | None = None, deadline: float | None = None) -> Path:
    """The git top level containing `start`, defaulting to the current directory."""
    origin = start or Path.cwd()
    out = _git(origin, "rev-parse", "--show-toplevel", deadline=deadline)
    return Path(out.decode("utf-8").strip())


def compute(root: Path, deadline: float | None = None) -> str:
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
    base = _base(root, deadline)
    digest.update(
        _git(root, "diff", base, "--binary", "--no-ext-diff", "--no-textconv", deadline=deadline)
    )

    listing = _git(
        root,
        "ls-files",
        "-z",
        "--others",
        "--exclude-per-directory=.gitignore",
        deadline=deadline,
    )
    for name in sorted(n for n in listing.split(b"\0") if n):
        digest.update(name)
        _hash_path(digest, root / os.fsdecode(name))

    # `git diff` trusts assume-unchanged and skip-worktree and never opens the file,
    # so an edit under either bit is in no diff. `-v` tags them: lowercase is
    # assume-unchanged, `S` is skip-worktree. Hash those files as they are on disk.
    for entry in sorted(
        e for e in _git(root, "ls-files", "-z", "-v", deadline=deadline).split(b"\0") if e
    ):
        tag, name = entry[:1], entry[2:]
        if tag == b"S" or tag.islower():
            digest.update(b"<unwatched>" + name)
            _hash_path(digest, root / os.fsdecode(name))

    return digest.hexdigest()


def _base(root: Path, deadline: float | None = None) -> str:
    """HEAD, or the empty tree before the first commit, when `diff HEAD` fails
    (M-09c0e74e6c). Asked of git, so a SHA-256 repository gets its own empty tree."""
    try:
        _git(root, "rev-parse", "--verify", "--quiet", "HEAD", deadline=deadline)
    except GitTimeoutError:
        raise  # a hang is not "no commits yet"
    except GitError:
        empty = _git(root, "hash-object", "-t", "tree", os.devnull, deadline=deadline)
        return empty.decode("ascii").strip()
    return "HEAD"


def _hash_path(digest: hashlib._Hash, path: Path) -> None:
    """Hash what `path` is: a link's target, a file's bytes, a directory's entries."""
    if path.is_symlink():
        digest.update(b"<symlink>" + os.fsencode(os.readlink(path)))
    elif path.is_dir():
        try:
            children = sorted(path.iterdir())
        except OSError as exc:
            # Unlistable to this user (inside an untracked nested repo, which git does
            # not descend into): hash what can be known, so the fingerprint stays
            # defined instead of raising.
            marker = f"{path}:{type(exc).__name__}:".encode("utf-8", "surrogateescape")
            digest.update(b"<unreadable-dir>" + marker + _stat_marker(path))
            return
        for child in children:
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


def head_commit(root: Path, deadline: float | None = None) -> str:
    """HEAD's object id from the trusted git, or "unknown" before the first commit."""
    try:
        out = _git(root, "rev-parse", "--verify", "--quiet", "HEAD", deadline=deadline)
    except (GitTimeoutError, NotAGitRepositoryError):
        raise  # a hang or a missing repository is not "no commits yet"
    except GitError:
        return "unknown"
    return out.decode("ascii").strip()


def main(argv: list[str]) -> int:
    """`state_fingerprint.py [--receipt] [ROOT]`: ROOT defaults to this file's repository.

    `--receipt` prints `COMMIT FINGERPRINT DIRTY` on one line for verify.sh's evidence
    bundle, so the commit and dirtiness it records come from the same trusted git as
    the fingerprint, not from whatever `git` is first on the gate's PATH. DIRTY is read
    off the fingerprint, as the Stop hook reads it.
    """
    receipt = bool(argv) and argv[0] == "--receipt"
    if receipt:
        argv = argv[1:]
    if len(argv) > 1:
        print("usage: state_fingerprint.py [--receipt] [ROOT]", file=sys.stderr)
        return 2
    try:
        root = repo_root(Path(argv[0]).resolve() if argv else OWN_ROOT)
        fingerprint = compute(root)
        if receipt:
            dirty = "false" if fingerprint == CLEAN_FINGERPRINT else "true"
            print(f"{head_commit(root)} {fingerprint} {dirty}")
        else:
            print(fingerprint)
    except NotAGitRepositoryError as exc:
        print(f"not a git repository: {exc}", file=sys.stderr)
        return 1
    except GitError as exc:
        print(f"git could not answer: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
