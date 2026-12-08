"""The Stop hook allows a stop only on malformed input, `stop_hook_active`, or a
matching passing bundle. Everything it cannot judge blocks.

A git timeout used to become `NotAGitRepositoryError`, which the hook treated as
"nothing to check" -- so a hung git waved through a session that changed code. Later
the hook found its repository from the process cwd, so `GIT_DIR=/nonexistent`,
`GIT_CEILING_DIRECTORIES`, a cwd outside the repo, or a `.git` moved aside all read as
"not a repository" and allowed the stop. The hook lives inside the repository it
guards, so it now takes the root from its own location and a missing `.git` there
blocks.

Each test installs a copy of the hook into a throwaway repository, because the hook
judges the repository it sits in, not the one the test process happens to be in.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import ModuleType

import psutil
import pytest
from fake_exe import write_fake

REPO_ROOT = Path(__file__).resolve().parent.parent
STOP_HOOK = REPO_ROOT / ".claude" / "hooks" / "require-proof-stop.py"
FINGERPRINT = REPO_ROOT / "scripts" / "state_fingerprint.py"
REAL_GIT = shutil.which("git") or "git"


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        [REAL_GIT, *args], cwd=str(repo), check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _install_hook(repo: Path) -> Path:
    """Copy the hook and the fingerprint helper into `repo`, where the hook judges."""
    (repo / ".claude" / "hooks").mkdir(parents=True)
    (repo / "scripts").mkdir()
    shutil.copy2(STOP_HOOK, repo / ".claude" / "hooks" / STOP_HOOK.name)
    shutil.copy2(FINGERPRINT, repo / "scripts" / FINGERPRINT.name)
    return repo / ".claude" / "hooks" / STOP_HOOK.name


@pytest.fixture
def dirty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repo carrying the hook, whose code changed after the last commit."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    (repo / "code.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub" / "keep.txt").write_text("k\n", encoding="utf-8")
    (repo / ".gitignore").write_text("zones/\n__pycache__/\n", encoding="utf-8")
    _install_hook(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
    (repo / "zones" / "verified").mkdir(parents=True)
    (repo / "code.py").write_text("x = 2\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    for name in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(repo)
    return repo


def _load_hook(repo: Path) -> ModuleType:
    path = repo / ".claude" / "hooks" / STOP_HOOK.name
    spec = importlib.util.spec_from_file_location("require_proof_stop_t", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fingerprint(repo: Path) -> str:
    out = subprocess.run(
        [sys.executable, str(FINGERPRINT), str(repo)],
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip()


def _write_bundle(repo: Path, fingerprint: str | None = None) -> None:
    bundle = {
        "verdict": "pass",
        "commit": _git(repo, "rev-parse", "HEAD"),
        "state_fingerprint": fingerprint if fingerprint is not None else _fingerprint(repo),
        "skipped": [],
        "steps": [{"step": "pytest", "result": "pass"}],
    }
    (repo / "zones" / "verified" / "latest.verified.json").write_text(json.dumps(bundle))


def _stop(
    hook: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> str:
    """Run the hook's main() on a normal Stop payload; return the block reason or ''."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"stop_hook_active": False})))
    assert hook.main() == 0, "the hook signals via stdout JSON, not its exit code"
    out = capsys.readouterr().out.strip()
    if not out:
        return ""
    decision = json.loads(out)
    assert decision.get("decision") == "block", out
    return str(decision["reason"])


def _run(repo: Path, cwd: Path, env: dict[str, str] | None = None) -> str:
    """Run the installed hook as the runtime does; return the block reason or ''."""
    base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    proc = subprocess.run(
        [sys.executable, str(repo / ".claude" / "hooks" / STOP_HOOK.name)],
        input=json.dumps({"stop_hook_active": False}),
        capture_output=True,
        text=True,
        cwd=str(cwd),
        env={**base, **(env or {})},
        check=False,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    if not proc.stdout.strip():
        return ""
    decision = json.loads(proc.stdout)
    assert decision.get("decision") == "block", proc.stdout
    return str(decision["reason"])


def _fails_with(message: str, code: int) -> str:
    """A fake-git action: print `message` to stderr and exit `code`."""
    return f"sys.stderr.write({message + chr(10)!r})\nsys.exit({code})\n"


# Starts a child of its own and waits on it, recording the child's pid: what a
# timeout has to kill along with git.
_SPAWNS_A_SLEEPING_CHILD = """
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1000)"])
SELF.with_name(SELF.name + ".child").write_text(str(child.pid))
child.wait()
"""


def _git_script(bindir: Path, pattern: str, action: str) -> Path:
    """A git that runs Python `action` when its argv matches the glob `pattern`, then
    the real git (unless `action` exited). Portable: see tests/fake_exe.py (D23)."""
    body = (
        "import fnmatch\n"
        f"if fnmatch.fnmatchcase(' '.join(sys.argv[1:]), {pattern!r}):\n"
        + textwrap.indent(textwrap.dedent(action), "    ")
        + f"\nsys.exit(subprocess.run([{REAL_GIT!r}, *sys.argv[1:]]).returncode)\n"
    )
    return write_fake(bindir, "git", body)


def _fake_git(
    hook: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pattern: str,
    action: str,
) -> Path:
    """Make a scripted git the one the hook trusts. PATH is not consulted any more, so
    this is the only way to stand one in. Returns the directory, for files `action`
    writes."""
    bindir = _git_script(tmp_path / "fakebin", pattern, action)
    monkeypatch.setattr(hook.state_fingerprint, "TRUSTED_GIT_DIRS", (str(bindir),))
    return bindir


# --- the allow path still works -------------------------------------------------------


def test_matching_passing_evidence_is_allowed(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_bundle(dirty)
    assert _stop(_load_hook(dirty), monkeypatch, capsys) == ""


# --- spoofing "not a repository" ------------------------------------------------------


def test_git_dir_pointing_nowhere_blocks(dirty: Path) -> None:
    assert _run(dirty, dirty, {"GIT_DIR": "/nonexistent"}), "GIT_DIR=/nonexistent allowed"


def test_a_ceiling_above_the_cwd_blocks(dirty: Path) -> None:
    reason = _run(dirty, dirty / "sub", {"GIT_CEILING_DIRECTORIES": str(dirty)})
    assert reason, "GIT_CEILING_DIRECTORIES hid the repository and the stop was allowed"


def test_a_cwd_outside_the_repository_blocks(dirty: Path, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert _run(dirty, outside), "a cwd outside the repository allowed the stop"


def test_a_git_directory_moved_aside_blocks_and_says_so(dirty: Path) -> None:
    (dirty / ".git").rename(dirty / ".git-aside")
    reason = _run(dirty, dirty)
    assert reason, "moving .git aside allowed the stop"
    assert ".git" in reason


def test_a_project_dir_that_is_not_the_hooks_repository_blocks(dirty: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    reason = _run(dirty, dirty, {"CLAUDE_PROJECT_DIR": str(other)})
    assert "CLAUDE_PROJECT_DIR" in reason


def test_a_work_tree_pointed_at_a_clean_copy_blocks(dirty: Path, tmp_path: Path) -> None:
    """GIT_WORK_TREE at a pristine checkout made `git status` report clean, so the
    dirty repository's session read as having changed nothing."""
    clean = tmp_path / "clean"
    clean.mkdir()
    _git(dirty, "--work-tree", str(clean), "checkout", "HEAD", "--", ".")
    _git(dirty, "reset", "-q")  # the checkout above refreshed the index from `clean`
    env = {"GIT_DIR": str(dirty / ".git"), "GIT_WORK_TREE": str(clean)}
    assert _run(dirty, clean, env), "a clean decoy work tree allowed the stop"


def test_matching_evidence_survives_git_env_in_the_caller(dirty: Path) -> None:
    """The hook scrubs GIT_*, so the gate's fingerprint still matches under it."""
    _write_bundle(dirty)
    assert _run(dirty, dirty, {"GIT_EXTERNAL_DIFF": "true", "GIT_INDEX_FILE": "/nonexistent"}) == ""


# --- git failures block --------------------------------------------------------------


def test_a_git_error_finding_the_repository_blocks(
    dirty: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    hook = _load_hook(dirty)
    _fake_git(
        hook,
        tmp_path,
        monkeypatch,
        "*rev-parse --show-toplevel*",
        _fails_with("fatal: detected dubious ownership in repository at '/x'", 128),
    )
    reason = _stop(hook, monkeypatch, capsys)
    assert "dubious ownership" in reason, "a git error was read as 'not a repository'"


def test_not_a_repository_from_git_blocks(
    dirty: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    hook = _load_hook(dirty)
    _fake_git(
        hook,
        tmp_path,
        monkeypatch,
        "*rev-parse --show-toplevel*",
        _fails_with("fatal: not a git repository (or any of the parent directories): .git", 128),
    )
    assert _stop(hook, monkeypatch, capsys), "'not a repository' allowed the stop"


def test_a_git_error_in_the_hooks_own_call_blocks(
    dirty: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed git call printed nothing, which read as a clean tree."""
    hook = _load_hook(dirty)
    _fake_git(hook, tmp_path, monkeypatch, "*diff*", _fails_with("fatal: something went wrong", 1))
    assert "something went wrong" in _stop(hook, monkeypatch, capsys)


def test_a_hung_git_blocks_within_the_deadline_and_dies_with_its_children(
    dirty: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The git timeout killed only the direct child. A `sh` wrapper's `sleep`
    survived it, holding the process tree open long after the hook gave up."""
    hook = _load_hook(dirty)
    bindir = _fake_git(hook, tmp_path, monkeypatch, "*diff*", _SPAWNS_A_SLEEPING_CHILD)
    monkeypatch.setattr(hook, "HOOK_DEADLINE_SECONDS", 2, raising=False)
    started = time.monotonic()
    reason = _stop(hook, monkeypatch, capsys)
    elapsed = time.monotonic() - started
    assert "timed out" in reason
    assert elapsed < 10, f"the hook took {elapsed:.1f}s against a 2s deadline"

    child = int((bindir / "git.child").read_text().strip())
    # psutil, not `os.kill(child, 0)`: on Windows that call TERMINATES the process.
    for _ in range(50):
        if not psutil.pid_exists(child):
            break
        time.sleep(0.1)
    else:
        psutil.Process(child).kill()
        pytest.fail("the hung git's child process survived the hook's timeout")


def test_the_deadline_is_total_not_per_call(
    dirty: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every call answering just inside a per-call timeout must still add up to a
    block once the hook's whole budget is spent."""
    _write_bundle(dirty)
    hook = _load_hook(dirty)
    _fake_git(hook, tmp_path, monkeypatch, "*", "time.sleep(1)")
    monkeypatch.setattr(hook, "HOOK_DEADLINE_SECONDS", 2.5, raising=False)
    started = time.monotonic()
    reason = _stop(hook, monkeypatch, capsys)
    assert "timed out" in reason, "slow-but-answering git calls ran past the deadline"
    assert time.monotonic() - started < 10


def test_a_bundle_whose_fingerprint_is_unknown_blocks_and_says_so(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """verify.sh records `unknown` when it could not fingerprint the tree."""
    _write_bundle(dirty, fingerprint="unknown")
    assert "could not fingerprint" in _stop(_load_hook(dirty), monkeypatch, capsys)


def test_an_unexpected_exception_blocks_and_says_why(
    dirty: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(*_args: object) -> bool:
        raise ZeroDivisionError("injected")

    hook = _load_hook(dirty)
    monkeypatch.setattr(hook, "_session_changed_code", boom)
    reason = _stop(hook, monkeypatch, capsys)
    assert "ZeroDivisionError" in reason and "injected" in reason


def test_settings_bound_the_stop_hook_above_its_own_deadline() -> None:
    """The runtime's hook timeout must outlast the hook's deadline, or the runtime
    kills it first and the block never reaches the session."""
    settings = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text("utf-8"))
    hook = _load_hook(REPO_ROOT)
    entries = [h for group in settings["hooks"]["Stop"] for h in group["hooks"]]
    stop = [h for h in entries if "require-proof-stop.py" in h["command"]]
    assert stop and isinstance(stop[0].get("timeout"), int)
    assert stop[0]["timeout"] > hook.HOOK_DEADLINE_SECONDS


# --- the git binary, its configuration, and local state ------------------------------
#
# None of these is a hard boundary -- an agent that can write .git/config or PATH can
# edit this hook -- see docs/decisions/D14-what-the-stop-hook-defends.md. They are
# here because each made a dirty tree read as clean by accident just as easily.


def _only_untracked(repo: Path) -> None:
    """Tracked files clean again; the session's change is one new, untracked module."""
    _git(repo, "checkout", "--", "code.py")
    (repo / "new_module.py").write_text("evil = 1\n", encoding="utf-8")


def test_a_clean_tree_is_allowed_without_evidence(dirty: Path) -> None:
    _git(dirty, "checkout", "--", "code.py")
    assert _run(dirty, dirty) == "", "a session that changed nothing was blocked"


def test_a_fake_git_first_on_path_is_not_used(dirty: Path, tmp_path: Path) -> None:
    """A `git` prepended to PATH that answers every question with silence made the
    dirty tree read as clean."""
    bindir = _git_script(
        tmp_path / "pathbin", "*", "SELF.with_name(SELF.name + '.ran').touch()\nsys.exit(0)\n"
    )
    reason = _run(dirty, dirty, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
    assert reason, "a fake git on PATH allowed the stop"
    assert not (bindir / "git.ran").exists(), "the hook ran the git it found on PATH"


def test_no_trusted_git_blocks(
    dirty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hook = _load_hook(dirty)
    monkeypatch.setattr(hook.state_fingerprint, "TRUSTED_GIT_DIRS", (str(tmp_path / "none"),))
    assert "trusted" in _stop(hook, monkeypatch, capsys)


def test_show_untracked_files_no_in_repo_config_blocks(dirty: Path) -> None:
    _only_untracked(dirty)
    _git(dirty, "config", "status.showUntrackedFiles", "no")
    assert _run(dirty, dirty), "status.showUntrackedFiles=no hid a new module"


def test_a_hostile_global_config_blocks(dirty: Path, tmp_path: Path) -> None:
    _only_untracked(dirty)
    home = tmp_path / "home"
    (home / ".config" / "git").mkdir(parents=True)
    (tmp_path / "ignore-all").write_text("*\n", encoding="utf-8")
    (home / ".gitconfig").write_text(
        "[status]\n\tshowUntrackedFiles = no\n"
        f"[core]\n\texcludesFile = {tmp_path / 'ignore-all'}\n",
        encoding="utf-8",
    )
    (home / ".config" / "git" / "ignore").write_text("*\n", encoding="utf-8")
    env = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")}
    assert _run(dirty, dirty, env), "a global config under HOME hid a new module"


def test_info_exclude_does_not_hide_a_new_module(dirty: Path) -> None:
    _only_untracked(dirty)
    (dirty / ".git" / "info").mkdir(exist_ok=True)
    (dirty / ".git" / "info" / "exclude").write_text("new_module.py\n", encoding="utf-8")
    assert _run(dirty, dirty), ".git/info/exclude hid a new module"


def test_an_fsmonitor_claiming_no_changes_blocks(dirty: Path, tmp_path: Path) -> None:
    """core.fsmonitor names a program git asks "what changed?"; one that always says
    "nothing" makes git skip looking at the files."""
    _git(dirty, "checkout", "--", "code.py")
    monitor = tmp_path / "fsmonitor.sh"
    monitor.write_text("#!/bin/sh\nprintf 'token\\0'\n", encoding="utf-8")
    monitor.chmod(0o755)
    _git(dirty, "config", "core.fsmonitor", str(monitor))
    _git(dirty, "status", "--porcelain")  # let git record the monitor's token
    time.sleep(1.1)  # past the index's racy-timestamp window
    (dirty / "code.py").write_text("x = 3\n", encoding="utf-8")
    assert _run(dirty, dirty), "an fsmonitor answering 'no changes' hid an edit"


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_an_index_flag_on_a_modified_file_blocks(dirty: Path, flag: str) -> None:
    _git(dirty, "update-index", flag, "code.py")
    assert _run(dirty, dirty), f"{flag} on the modified file allowed the stop"


def test_matching_evidence_survives_a_different_global_config(dirty: Path, tmp_path: Path) -> None:
    """The gate and the hook can run under different HOMEs. A global setting that only
    reshapes `git diff` output (diff.noprefix) made the same tree fingerprint twice
    differently, and real evidence read as stale."""
    _write_bundle(dirty)
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[diff]\n\tnoprefix = true\n", encoding="utf-8")
    assert _run(dirty, dirty, {"HOME": str(home), "XDG_CONFIG_HOME": str(home)}) == ""
