"""Two different edits must never share a fingerprint.

The gate's evidence is matched to the tree by this fingerprint. `git diff HEAD`
prints only "Binary files differ" for a binary change -- and the same for any file
marked `-diff` in .gitattributes -- so two different edits to such a file gave the
same fingerprint, and evidence for one passed as evidence for the other.
Audit finding M-f6cb2b57f0.
"""

import ast
import importlib.util
import os
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parent.parent


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "state_fingerprint_t", REPO / "scripts" / "state_fingerprint.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fp = _load()


def _repo(tmp: Path, name: str, first: bytes, attributes: str = "") -> Path:
    def git(*a: str) -> None:
        subprocess.run(["git", *a], cwd=tmp, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    if attributes:
        (tmp / ".gitattributes").write_text(attributes)
    (tmp / name).write_bytes(first)
    git("add", "-A")
    git("commit", "-qm", "base")
    return tmp


@pytest.mark.parametrize(
    ("name", "attributes"),
    [("blob.bin", ""), ("notes.txt", "notes.txt -diff\n")],
)
def test_different_edits_give_different_fingerprints(
    tmp_path: Path, name: str, attributes: str
) -> None:
    root = _repo(tmp_path, name, b"\x00\x01base", attributes)
    (root / name).write_bytes(b"\x00\x01edit one")
    one = fp.compute(root)
    (root / name).write_bytes(b"\x00\x01edit two")
    two = fp.compute(root)
    assert one != two


def test_an_external_diff_driver_cannot_blind_the_fingerprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # GIT_EXTERNAL_DIFF (or diff.external in any config) hands the diff to a program
    # whose output git then prints instead -- `true` prints nothing at all.
    root = _repo(tmp_path, "code.py", b"x = 1\n")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "true")
    (root / "code.py").write_bytes(b"x = 2\n")
    one = fp.compute(root)
    (root / "code.py").write_bytes(b"x = 3\n")
    two = fp.compute(root)
    assert one != two


# --- untracked paths the listing used to hash as a constant --------------------------


@pytest.mark.parametrize("name", ["é.txt", 'quote".txt', "back\\slash.txt", "tab\there.txt"])
def test_an_untracked_file_with_a_quoted_name_is_hashed_by_content(
    tmp_path: Path, name: str
) -> None:
    """M-270950fd1b: without -z, `ls-files` C-quotes such names (core.quotePath), so
    `root / name` named no file and every edit hashed as the same placeholder."""
    root = _repo(tmp_path, "tracked.txt", b"base")
    (root / name).write_bytes(b"edit one")
    one = fp.compute(root)
    (root / name).write_bytes(b"edit two")
    assert fp.compute(root) != one


def test_an_untracked_symlink_is_hashed_by_its_target(tmp_path: Path) -> None:
    """M-b9035f9d30/M-fad655515b: a symlink to a directory is unreadable as bytes, so
    re-pointing it changed nothing in the fingerprint."""
    root = _repo(tmp_path, "tracked.txt", b"base")
    (root / "a").mkdir()
    (root / "b").mkdir()
    (root / "a" / "x").write_text("1")
    (root / "b" / "x").write_text("1")
    (root / "link").symlink_to("a", target_is_directory=True)
    one = fp.compute(root)
    (root / "link").unlink()
    (root / "link").symlink_to("b", target_is_directory=True)
    assert fp.compute(root) != one


def test_an_untracked_nested_repository_is_hashed_by_its_files(tmp_path: Path) -> None:
    """M-fad655515b: `ls-files --others` lists a nested repo as `dir/`, which
    read_bytes cannot read, so every edit inside it shared one fingerprint."""
    root = _repo(tmp_path, "tracked.txt", b"base")
    nested = root / "nested"
    nested.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=nested, check=True, capture_output=True)
    (nested / "module.py").write_text("one = 1\n")
    one = fp.compute(root)
    (nested / "module.py").write_text("two = 2\n")
    assert fp.compute(root) != one


# --- git failures are the documented error -------------------------------------------


def test_a_missing_directory_is_not_a_git_repository(tmp_path: Path) -> None:
    """M-acd17fbc9a: a missing cwd raised FileNotFoundError past the documented
    NotAGitRepositoryError, so the CLI's handler never saw it."""
    with pytest.raises(fp.NotAGitRepositoryError):
        fp.repo_root(tmp_path / "does-not-exist")


def test_a_directory_outside_any_repository_is_not_a_git_repository(tmp_path: Path) -> None:
    with pytest.raises(fp.NotAGitRepositoryError):
        fp.repo_root(tmp_path)


# Every other failure is a GitError that is NOT NotAGitRepositoryError: the Stop hook
# allows on "no repository" and must block on everything else. Calling a hung git
# "not a repository" let a hung git wave a code-changing session through.


def test_a_missing_git_is_a_git_error_not_a_missing_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(fp.GitError) as raised:
        fp.repo_root(tmp_path)
    assert not isinstance(raised.value, fp.NotAGitRepositoryError)


def test_a_hung_git_is_a_git_error_not_a_missing_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-7bd64d0e06: the git call had no timeout, so a hung git hung the Stop hook."""
    seen: dict[str, object] = {}

    def hang(*args: object, **kwargs: object) -> object:
        seen.update(kwargs)
        raise subprocess.TimeoutExpired(cmd="git", timeout=float(str(kwargs.get("timeout"))))

    monkeypatch.setattr(fp.subprocess, "run", hang)
    with pytest.raises(fp.GitError) as raised:
        fp.repo_root(REPO)
    assert not isinstance(raised.value, fp.NotAGitRepositoryError)
    assert "timed out" in str(raised.value)
    assert isinstance(seen.get("timeout"), (int, float))


def test_a_failing_git_is_a_git_error_not_a_missing_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(cmd: list[str], *args: object, **kwargs: object) -> object:
        return subprocess.CompletedProcess(cmd, 128, b"", b"fatal: detected dubious ownership")

    monkeypatch.setattr(fp.subprocess, "run", refuse)
    with pytest.raises(fp.GitError) as raised:
        fp.repo_root(REPO)
    assert not isinstance(raised.value, fp.NotAGitRepositoryError)


def test_a_repository_with_no_commits_still_has_a_fingerprint(tmp_path: Path) -> None:
    """M-09c0e74e6c: `git diff HEAD` fails before the first commit."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "a.txt").write_text("one")
    one = fp.compute(tmp_path)
    (tmp_path / "a.txt").write_text("two")
    assert fp.compute(tmp_path) != one


def test_the_script_runs_under_the_oldest_python_it_can_meet(tmp_path: Path) -> None:
    """M-04846028db: `Path | None` evaluated at import is a TypeError before 3.10, and
    the shebang is `python3` -- /usr/bin/python3 on macOS is 3.9."""
    source = (REPO / "scripts" / "state_fingerprint.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    futures = {
        alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "__future__"
        for alias in node.names
    }
    assert "annotations" in futures, "annotations are evaluated at import time"

    # And where an old interpreter is to hand, actually run it there.
    old = Path("/usr/bin/python3")
    if old.exists():
        probe = subprocess.run(
            [str(old), "-c", "import sys; print(sys.version_info >= (3, 10))"],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.stdout.strip() == "False":
            ran = subprocess.run(
                [str(old), str(REPO / "scripts" / "state_fingerprint.py")],
                cwd=REPO,
                capture_output=True,
                text=True,
                check=False,
            )
            assert "TypeError" not in ran.stderr, ran.stderr


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads all")
def test_an_unreadable_untracked_file_still_changes_the_fingerprint(tmp_path: Path) -> None:
    """M-b9035f9d30: an OSError on read hashed a constant, so any edit to a file the
    gate's user cannot read was invisible. Its size and mtime still are not."""
    root = _repo(tmp_path, "tracked.txt", b"base")
    secret = root / "write_only.txt"
    secret.write_bytes(b"one")
    secret.chmod(0o200)
    try:
        one = fp.compute(root)
        secret.write_bytes(b"a longer second edit")
        two = fp.compute(root)
    finally:
        secret.chmod(0o600)
    assert one != two


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads all")
def test_an_unreadable_directory_in_a_nested_repository_has_a_defined_fingerprint(
    tmp_path: Path,
) -> None:
    """iterdir() on a directory this user cannot list raised PermissionError, so the
    fingerprint -- and the gate's evidence -- was undefined for the whole tree."""
    root = _repo(tmp_path, "tracked.txt", b"base")
    nested = root / "nested"
    nested.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=nested, check=True, capture_output=True)
    (nested / "module.py").write_text("one = 1\n")
    locked = nested / "locked"
    locked.mkdir()
    (locked / "inside.txt").write_text("x")
    locked.chmod(0o000)
    try:
        one = fp.compute(root)
        two = fp.compute(root)
        (nested / "module.py").write_text("two = 2\n")
        three = fp.compute(root)
    finally:
        locked.chmod(0o700)
    assert one == two, "the same tree must fingerprint the same"
    assert three != one, "a readable sibling's edit must still move the fingerprint"
    assert fp.compute(root) != three, "becoming readable is a change too"
