"""An agent worktree nested under `.claude/worktrees/` is not source.

The harness gives every verifier subagent a full checkout at
`.claude/worktrees/agent-*`, inside this repository. Before it was excluded, the
gate's hooks lint walked into that copy (316 ruff errors that were not in this
tree), `test_there_is_exactly_one_windows_installer` found two `install.ps1`, and
the state fingerprint hashed an untracked tree on every Stop.

Each test builds a temp copy with a fake nested checkout and runs the gate's own
text against it, so the exclusion is checked where it lives, not restated here.
Only `.claude/worktrees/` may be skipped: `.claude/hooks/` must still be linted.
"""

import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
VERIFY_SH = REPO_ROOT / "scripts" / "verify.sh"
RUFF_CFG = "packages/scheduler/pyproject.toml"

# Ruff F401 (unused import) and F821 (undefined name): fails any config.
BAD_PY = "import os\n\nundefined_name\n"


def _hooks_lint_commands() -> list[list[str]]:
    """The `ruff (hooks)` steps exactly as `scripts/verify.sh` runs them."""
    commands = []
    for line in VERIFY_SH.read_text(encoding="utf-8").splitlines():
        if line.startswith('run_step "ruff') and "(hooks)" in line:
            argv = shlex.split(line)[2:]
            subst = {"$PY": sys.executable, "$RUFF_CFG": RUFF_CFG}
            commands.append([subst.get(a, a) for a in argv])
    assert len(commands) == 2, f"expected ruff check + format hook steps, got {commands}"
    return commands


def _tree(tmp_path: Path, *, bad_hook: bool) -> Path:
    root = tmp_path / "repo"
    (root / "packages" / "scheduler").mkdir(parents=True)
    shutil.copy(REPO_ROOT / RUFF_CFG, root / RUFF_CFG)
    shutil.copy(REPO_ROOT / ".gitignore", root / ".gitignore")
    hooks = root / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "ok.py").write_text('"""A clean hook."""\n', encoding="utf-8")
    if bad_hook:
        (hooks / "bad.py").write_text(BAD_PY, encoding="utf-8")
    nested = root / ".claude" / "worktrees" / "agent-deadbeef"
    (nested / ".claude" / "hooks").mkdir(parents=True)
    (nested / ".claude" / "hooks" / "bad.py").write_text(BAD_PY, encoding="utf-8")
    (nested / "install.ps1").write_text("# nested copy\n", encoding="utf-8")
    (root / "install.ps1").write_text("# the real one\n", encoding="utf-8")
    return root


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)


def test_the_hooks_lint_skips_a_nested_agent_worktree(tmp_path: Path) -> None:
    root = _tree(tmp_path, bad_hook=False)
    for cmd in _hooks_lint_commands():
        result = _run(cmd, root)
        assert result.returncode == 0, f"{cmd} linted the nested worktree:\n{result.stdout}"


def test_the_hooks_lint_still_lints_the_hooks(tmp_path: Path) -> None:
    root = _tree(tmp_path, bad_hook=True)
    check = _hooks_lint_commands()[0]
    result = _run(check, root)
    assert result.returncode != 0
    # ruff prints paths with the platform's separator: `.claude\hooks\bad.py` on
    # Windows (D23). The file must still be named; only the separator is normalised.
    assert ".claude/hooks/bad.py" in result.stdout.replace("\\", "/")
    assert "worktrees" not in result.stdout


def test_the_installer_count_skips_a_nested_agent_worktree(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "tests"))
    try:
        from test_installer_paths import windows_installers
    finally:
        sys.path.remove(str(REPO_ROOT / "tests"))
    assert windows_installers(_tree(tmp_path, bad_hook=False)) == ["install.ps1"]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_committed_gitignore_ignores_agent_worktrees_and_not_hooks(tmp_path: Path) -> None:
    root = _tree(tmp_path, bad_hook=False)
    _run(["git", "init", "-q"], root)
    ignored = _run(["git", "check-ignore", ".claude/worktrees/agent-deadbeef/install.ps1"], root)
    assert ignored.returncode == 0, "the committed .gitignore does not ignore .claude/worktrees/"
    for source in (".claude/hooks/ok.py", ".claude/settings.json", "install.ps1"):
        assert _run(["git", "check-ignore", source], root).returncode == 1, source
