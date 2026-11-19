"""The gate refuses a tree where git tracks a file its own ignore rules exclude.

`.claude/worktrees/` is ignored and the hooks lint skips it, on the understanding
that nothing there is source. A file force-added there (`git add -f`) would be
tracked, shipped and fingerprinted, yet escape the lint. The same holds for any
ignored path the gate skips. `git ls-files -ci --exclude-standard` lists exactly
those files; the gate fails unless it lists none.

Each test runs the gate's own `run_step` line, so the check is tested where it
lives, against a temp repository.
"""

import shlex
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
VERIFY_SH = REPO_ROOT / "scripts" / "verify.sh"
STEP = "tracked ignored files"


def _gate_command(root: Path) -> list[str]:
    """The step exactly as `scripts/verify.sh` runs it, pointed at `root`."""
    lines = [
        line
        for line in VERIFY_SH.read_text(encoding="utf-8").splitlines()
        if line.startswith(f'run_step "{STEP}"')
    ]
    assert len(lines) == 1, f"scripts/verify.sh must run the {STEP!r} step once: {lines}"
    argv = shlex.split(lines[0])[2:]
    out = [a.replace("$PY", sys.executable).replace("$REPO_ROOT", str(REPO_ROOT)) for a in argv]
    # The last argument is the tree to check.
    assert out[-1] == str(REPO_ROOT), f"the step must check the repository root: {out}"
    return [*out[:-1], str(root)]


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _repo(tmp_path: Path, *, planted: bool) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    shutil.copy(REPO_ROOT / ".gitignore", root / ".gitignore")
    (root / "ok.py").write_text('"""Source."""\n', encoding="utf-8")
    _git(root, "add", ".gitignore", "ok.py")
    nested = root / ".claude" / "worktrees" / "agent-deadbeef"
    nested.mkdir(parents=True)
    (nested / "bad.py").write_text("import os\n", encoding="utf-8")
    if planted:
        _git(root, "add", "-f", ".claude/worktrees/agent-deadbeef/bad.py")
    return root


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        _gate_command(root), capture_output=True, text=True, timeout=60, check=False
    )


def test_a_force_added_ignored_file_fails_the_gate(tmp_path: Path) -> None:
    proc = _run(_repo(tmp_path, planted=True))
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert ".claude/worktrees/agent-deadbeef/bad.py" in proc.stdout


def test_an_ignored_untracked_file_does_not(tmp_path: Path) -> None:
    proc = _run(_repo(tmp_path, planted=False))
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_a_tree_git_cannot_read_fails_closed(tmp_path: Path) -> None:
    proc = _run(tmp_path)  # not a repository: no answer is not "nothing tracked"
    assert proc.returncode != 0, proc.stdout + proc.stderr
