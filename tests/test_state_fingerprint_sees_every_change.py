"""Two different edits must never share a fingerprint.

The gate's evidence is matched to the tree by this fingerprint. `git diff HEAD`
prints only "Binary files differ" for a binary change -- and the same for any file
marked `-diff` in .gitattributes -- so two different edits to such a file gave the
same fingerprint, and evidence for one passed as evidence for the other.
Audit finding M-f6cb2b57f0.
"""

import ast
import importlib.util
import ntpath
import os
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import psutil
import pytest
from fake_exe import write_fake

REPO = Path(__file__).resolve().parent.parent

# A git wrapper that starts a child of its own and waits on it, recording the child's
# pid: what a timeout has to kill along with git.
_SPAWNS_A_SLEEPING_CHILD = """
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1000)"])
SELF.with_name(SELF.name + ".child").write_text(str(child.pid))
child.wait()
"""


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


@pytest.mark.parametrize(
    ("attributes", "config"),
    [
        # A textconv filter: git diffs its output, and `true` prints nothing, so
        # both sides of every edit convert to "" (pinned by --no-textconv).
        ("code.py diff=hide\n", ("diff.hide.textconv", "true")),
        # A per-driver external command chosen by .gitattributes (--no-ext-diff).
        ("code.py diff=hide\n", ("diff.hide.command", "true")),
        # diff.external in the repository's own config (--no-ext-diff).
        ("", ("diff.external", "true")),
    ],
    ids=["textconv", "driver-command", "diff-external"],
)
def test_a_diff_driver_in_repo_config_cannot_blind_the_fingerprint(
    tmp_path: Path, attributes: str, config: tuple[str, str]
) -> None:
    """D14 lists these as pinned. Repository config is not scrubbed (only system and
    global config are), so the diff flags are what stop it."""
    root = _repo(tmp_path, "code.py", b"x = 1\n", attributes)
    subprocess.run(["git", "config", *config], cwd=root, check=True)
    (root / "code.py").write_bytes(b"x = 2\n")
    one = fp.compute(root)
    (root / "code.py").write_bytes(b"x = 3\n")
    assert fp.compute(root) != one


# --- untracked paths the listing used to hash as a constant --------------------------


# D23: Windows forbids `"`, `\` and tab in file names, so those three cannot be
# created there at all; `é.txt` still runs everywhere.
_WINDOWS_FORBIDS = pytest.mark.skipif(
    sys.platform == "win32", reason="Windows forbids this character in a file name (D23)"
)


@pytest.mark.parametrize(
    "name",
    [
        "é.txt",
        pytest.param('quote".txt', marks=_WINDOWS_FORBIDS),
        pytest.param("back\\slash.txt", marks=_WINDOWS_FORBIDS),
        pytest.param("tab\there.txt", marks=_WINDOWS_FORBIDS),
    ],
)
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
    """No git in any trusted directory: refuse, do not fall back to PATH."""
    monkeypatch.setattr(fp, "TRUSTED_GIT_DIRS", (str(tmp_path / "empty"),))
    with pytest.raises(fp.GitError) as raised:
        fp.repo_root(tmp_path)
    assert not isinstance(raised.value, fp.NotAGitRepositoryError)
    assert "trusted" in str(raised.value)


def _fake_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> Path:
    """Make a scripted git the trusted one -- the only way a test can stand one in,
    because PATH is no longer consulted. `body` is Python; see tests/fake_exe.py."""
    bindir = write_fake(tmp_path / "fakebin", "git", body)
    monkeypatch.setattr(fp, "TRUSTED_GIT_DIRS", (str(bindir),))
    return bindir


def test_a_fake_git_first_on_path_is_not_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """git was found through PATH, so a `git` prepended to it chose the fingerprint."""
    (tmp_path / "repo").mkdir()
    root = _repo(tmp_path / "repo", "code.py", b"x = 1\n")
    (root / "code.py").write_bytes(b"x = 2\n")
    expected = fp.compute(root)
    bindir = write_fake(
        tmp_path / "fakebin", "git", "SELF.with_name(SELF.name + '.ran').touch()\nsys.exit(0)\n"
    )
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    assert fp.compute(root) == expected
    assert not (bindir / "git.ran").exists(), "the git first on PATH was run"


def test_a_hung_git_is_a_git_error_not_a_missing_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M-7bd64d0e06: the git call had no timeout, so a hung git hung the Stop hook."""
    _fake_git(tmp_path, monkeypatch, "time.sleep(1000)")
    monkeypatch.setattr(fp, "GIT_TIMEOUT_SECONDS", 1)
    started = time.monotonic()
    with pytest.raises(fp.GitError) as raised:
        fp.repo_root(REPO)
    assert not isinstance(raised.value, fp.NotAGitRepositoryError)
    assert "timed out" in str(raised.value)
    assert time.monotonic() - started < 10


def test_a_timeout_kills_the_hung_gits_children_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Killing only the direct child left a wrapper's `sleep` running afterwards."""
    bindir = _fake_git(tmp_path, monkeypatch, _SPAWNS_A_SLEEPING_CHILD)
    # 5 s, not 1: the first exec of a just-written script can stall past a second on
    # macOS (it is scanned before it runs), and a wrapper killed before it forked its
    # child leaves no child to check -- that was a flake, not the defect. The
    # assertion is unchanged: the child must be dead after the timeout.
    monkeypatch.setattr(fp, "GIT_TIMEOUT_SECONDS", 5)
    with pytest.raises(fp.GitTimeoutError):
        fp.repo_root(REPO)
    child = int((bindir / "git.child").read_text().strip())
    # psutil, not `os.kill(child, 0)`: on Windows that call TERMINATES the process,
    # which would make this check pass by doing the killing itself.
    for _ in range(50):
        if not psutil.pid_exists(child):
            return
        time.sleep(0.1)
    psutil.Process(child).kill()
    pytest.fail("the hung git's child outlived the timeout")


def test_a_passed_deadline_refuses_without_running_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bindir = _fake_git(
        tmp_path, monkeypatch, "SELF.with_name(SELF.name + '.ran').touch()\nsys.exit(0)\n"
    )
    with pytest.raises(fp.GitTimeoutError):
        fp.repo_root(REPO, deadline=time.monotonic() - 1)
    assert not (bindir / "git.ran").exists()


def test_a_failing_git_is_a_git_error_not_a_missing_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_git(
        tmp_path,
        monkeypatch,
        "sys.stderr.write('fatal: detected dubious ownership\\n')\nsys.exit(128)\n",
    )
    with pytest.raises(fp.GitError) as raised:
        fp.repo_root(REPO)
    assert not isinstance(raised.value, fp.NotAGitRepositoryError)
    assert "dubious ownership" in str(raised.value)


@pytest.mark.parametrize(
    "spoof",
    [
        {"GIT_DIR": "/nonexistent"},
        {"GIT_INDEX_FILE": "/nonexistent-index"},
        {"GIT_WORK_TREE": "/"},
        {"GIT_CEILING_DIRECTORIES": "/"},
    ],
)
def test_git_env_does_not_reach_the_fingerprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spoof: dict[str, str]
) -> None:
    """The gate and the Stop hook must hash the same tree whatever GIT_* the caller
    carries, or a passing bundle can be made to match code it never saw."""
    root = _repo(tmp_path, "code.py", b"x = 1\n")
    (root / "code.py").write_bytes(b"x = 2\n")
    expected = fp.compute(root)
    for name, value in spoof.items():
        monkeypatch.setenv(name, value)
    assert fp.compute(root) == expected


def test_the_cli_fingerprints_the_root_it_is_given(tmp_path: Path) -> None:
    """verify.sh passes its root explicitly; the cwd must not choose the tree."""
    root = tmp_path / "a"
    root.mkdir()
    _repo(root, "code.py", b"x = 1\n")
    (root / "code.py").write_bytes(b"x = 2\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    env = {**os.environ, "GIT_DIR": "/nonexistent"}
    out = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "state_fingerprint.py"), str(root)],
        cwd=elsewhere,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == fp.compute(root)


def test_the_receipt_takes_commit_and_dirtiness_from_trusted_git(tmp_path: Path) -> None:
    """verify.sh records `commit` and `working_tree_dirty` from `--receipt`. A fake
    `git` first on PATH that claims a clean tree at another commit must not be heard."""
    root = tmp_path / "a"
    root.mkdir()
    _repo(root, "code.py", b"x = 1\n")
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()
    bindir = write_fake(tmp_path / "fakebin", "git", "print('0' * 40)\n")
    env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}"}

    def receipt() -> list[str]:
        out = subprocess.run(
            [
                sys.executable,
                str(REPO / "scripts" / "state_fingerprint.py"),
                "--receipt",
                str(root),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert out.returncode == 0, out.stderr
        return out.stdout.split()

    assert receipt() == [head, fp.CLEAN_FINGERPRINT, "false"]
    (root / "code.py").write_bytes(b"x = 2\n")
    assert receipt() == [head, fp.compute(root), "true"]


def test_verify_sh_runs_no_git_of_its_own() -> None:
    """Every git answer in the evidence bundle comes from the helper's trusted git.
    A bare `git` in verify.sh is whatever is first on the gate's PATH."""
    script = (REPO / "scripts" / "verify.sh").read_text(encoding="utf-8")
    code = [ln for ln in script.splitlines() if not ln.lstrip().startswith("#")]
    bare = [ln for ln in code if any(t in ln for t in ("$(git ", "`git ", "&& git ", "; git "))]
    assert not bare, f"verify.sh calls git directly: {bare}"
    assert 'state_fingerprint.py" --receipt' in script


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


# --- configuration and local state that used to choose what git reported -----------


def test_a_file_hidden_by_info_exclude_still_changes_the_fingerprint(tmp_path: Path) -> None:
    """`.git/info/exclude` is local and invisible to review; only committed .gitignore
    files may decide what the fingerprint skips."""
    root = _repo(tmp_path, "tracked.txt", b"base")
    (root / ".git" / "info").mkdir(exist_ok=True)
    (root / ".git" / "info" / "exclude").write_text("hidden.py\n")
    before = fp.compute(root)
    (root / "hidden.py").write_text("evil = 1\n")
    assert fp.compute(root) != before


@pytest.mark.parametrize("where", ["home-gitconfig", "xdg-ignore", "repo-excludesfile"])
def test_an_excludes_file_outside_the_tree_does_not_hide_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    (tmp_path / "repo").mkdir()
    root = _repo(tmp_path / "repo", "tracked.txt", b"base")
    home = tmp_path / "home"
    (home / ".config" / "git").mkdir(parents=True)
    (tmp_path / "ignore-all").write_text("*\n")
    if where == "home-gitconfig":
        (home / ".gitconfig").write_text(f"[core]\n\texcludesFile = {tmp_path / 'ignore-all'}\n")
    elif where == "xdg-ignore":
        (home / ".config" / "git" / "ignore").write_text("*\n")
    else:
        subprocess.run(
            ["git", "config", "core.excludesFile", str(tmp_path / "ignore-all")],
            cwd=root,
            check=True,
            capture_output=True,
        )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    before = fp.compute(root)
    (root / "new.py").write_text("x = 1\n")
    assert fp.compute(root) != before


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_an_index_flag_does_not_hide_an_edit_to_a_tracked_file(tmp_path: Path, flag: str) -> None:
    """`git diff` trusts these index bits and never looks at the file."""
    root = _repo(tmp_path, "code.py", b"x = 1\n")
    subprocess.run(["git", "update-index", flag, "code.py"], cwd=root, check=True)
    before = fp.compute(root)
    (root / "code.py").write_bytes(b"x = 2\n")
    after = fp.compute(root)
    (root / "code.py").write_bytes(b"x = 3\n")
    assert len({before, after, fp.compute(root)}) == 3


def test_a_clean_tree_fingerprints_as_clean(tmp_path: Path) -> None:
    """The Stop hook reads "nothing changed" off this value, not off `git status`."""
    root = _repo(tmp_path, "code.py", b"x = 1\n")
    assert fp.compute(root) == fp.CLEAN_FINGERPRINT
    (root / "new.py").write_text("y = 1\n")
    assert fp.compute(root) != fp.CLEAN_FINGERPRINT


def _crlf_checkout(tmp: Path) -> Path:
    """What Git for Windows leaves on disk: LF in the index, CRLF in the working tree.

    Its system config sets `core.autocrlf=true`; the fingerprint drops system config
    on purpose, so the value has to be supplied by the fingerprint itself (D23).
    """

    def git(*a: str) -> None:
        subprocess.run(
            ["git", "-c", "core.autocrlf=true", *a], cwd=tmp, check=True, capture_output=True
        )

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    code = tmp / "code.py"
    code.write_bytes(b"x = 1\r\ny = 2\r\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    # Make git re-read the file, on every platform, every time. Left as written,
    # whether it did was a race: an index entry written in the same second as the file
    # is "racily clean" and gets rehashed; a settled one is trusted on stat alone, and
    # then both D23 tests below pass or fail without git ever comparing the bytes.
    # macOS CI hit the settled case (2026-12-09). So settle the entry deliberately --
    # age the file well behind the index, then refresh -- and then move the file's
    # mtime again: the cached stat no longer matches, and git must rehash, which is
    # the comparison the autocrlf override exists to change.
    settled = time.time() - 120
    os.utime(code, (settled, settled))
    git("update-index", "--refresh")
    os.utime(code, (settled + 60, settled + 60))
    return tmp


def test_a_crlf_checkout_on_windows_fingerprints_as_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D23: on Windows a CRLF checkout of LF blobs is not a change.

    Without autocrlf, every text file git rehashes reads as modified, and the Stop
    hook blocked a session that had changed nothing.
    """
    root = _crlf_checkout(tmp_path)
    monkeypatch.setattr(fp, "IS_WINDOWS", True, raising=False)
    assert fp.compute(root) == fp.CLEAN_FINGERPRINT
    # Still sees a real edit.
    (root / "code.py").write_bytes(b"x = 1\r\ny = 3\r\n")
    assert fp.compute(root) != fp.CLEAN_FINGERPRINT


def test_a_crlf_checkout_elsewhere_is_still_a_change(tmp_path: Path) -> None:
    """Off Windows nothing set autocrlf, so CRLF over LF blobs really is an edit."""
    if sys.platform == "win32":
        pytest.skip("this is the non-Windows half of D23's line-ending rule")
    root = _crlf_checkout(tmp_path)
    assert fp.compute(root) != fp.CLEAN_FINGERPRINT


def test_on_windows_a_timeout_ends_the_whole_process_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D23: Windows has no process groups, so `os.killpg` is not there and the old
    fallback, `Popen.kill`, ended only the direct child: a git wrapper's children (or
    git's own helpers) outlived the timeout. `taskkill /T` ends the tree."""
    ran: list[list[str]] = []

    class Proc:
        pid = 4242
        stdout = None
        stderr = None
        killed = False

        def kill(self) -> None:
            self.killed = True

        def wait(self) -> int:
            return 1

    def fake_run(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(fp, "IS_WINDOWS", True)
    monkeypatch.setattr(fp.subprocess, "run", fake_run)
    proc = Proc()
    fp._kill_tree(proc)
    assert ran, "no taskkill was run"
    argv = ran[0]
    assert ntpath.basename(argv[0]).lower() == "taskkill.exe"
    assert ntpath.isabs(argv[0]), "taskkill resolved through PATH, which is the caller's"
    assert argv[1:] == ["/F", "/T", "/PID", "4242"]
