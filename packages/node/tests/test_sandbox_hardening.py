"""The Docker sandbox must contain what it runs, and its inputs must not be options.

- `docker run` had no --cap-drop, no-new-privileges, pids limit or read-only rootfs
  (audit finding M-713b106587).
- An image of "--privileged" went into argv as an option (M-a39af66c42).
- A branch name of "--orphan" or "-x" went into git argv as an option, and the
  request model accepted any branch string (M-4dc387263e).
- The worktree path is predictable in the shared temp dir, and a directory another
  user pre-created there was used and rmtree'd (M-95edac11bc).

WorktreeManager has no caller in node's source today; these harden the code it ships.
"""

import os
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from node.core.runtime import WorktreeManager
from node.models.inference import InferenceRequest


class Proc:
    returncode = 0

    async def communicate(self) -> tuple[bytes, bytes]:
        return b"", b""

    async def wait(self) -> int:
        return 0


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    seen: list[tuple[str, ...]] = []

    async def fake_exec(*args: str, **kwargs: Any) -> Proc:
        seen.append(args)
        return Proc()

    monkeypatch.setattr("node.core.runtime.asyncio.create_subprocess_exec", fake_exec)
    return seen


@pytest.mark.anyio
async def test_the_container_is_locked_down(calls: list[tuple[str, ...]]) -> None:
    manager = WorktreeManager(repo_path=".")
    manager._worktrees["b"] = "/tmp/wt-b"
    await manager.execute_in_sandbox("b", ["true"], image="alpine")

    run = next(c for c in calls if c[:2] == ("docker", "run"))
    argv = " ".join(run)
    for flag in (
        # The network pin lives here, not only in the Docker integration test, whose
        # nonzero-exit check also passes on a host that cannot reach 8.8.8.8 and is
        # skipped where Docker is absent (M-bf4122b0c0).
        "--network none",
        "--memory 512m",
        "--cap-drop ALL",
        "--security-opt no-new-privileges",
        "--pids-limit",
        "--read-only",
    ):
        assert flag in argv, flag
    assert run.index("alpine") > run.index("--read-only")


@pytest.mark.anyio
async def test_the_read_only_root_has_a_scratch_tmp(calls: list[tuple[str, ...]]) -> None:
    """--read-only alone leaves tools that write /tmp failing inside the sandbox."""
    manager = WorktreeManager(repo_path=".")
    manager._worktrees["b"] = "/tmp/wt-b"
    await manager.execute_in_sandbox("b", ["true"], image="alpine")

    run = next(c for c in calls if c[:2] == ("docker", "run"))
    flag = run.index("--tmpfs")
    assert run[flag + 1] == "/tmp"
    assert run.index("alpine") > flag


@pytest.mark.anyio
@pytest.mark.parametrize("image", ["--privileged", "-v/:/host", ""])
async def test_an_image_that_is_an_option_is_refused(
    calls: list[tuple[str, ...]], image: str
) -> None:
    manager = WorktreeManager(repo_path=".")
    manager._worktrees["b"] = "/tmp/wt-b"
    with pytest.raises(ValueError):
        await manager.execute_in_sandbox("b", ["true"], image=image)
    assert not any(c[:2] == ("docker", "run") for c in calls)


BAD_BRANCHES = ["--orphan", "-x", "a..b", "a b", "/abs", "x.lock", "a//b"]


@pytest.mark.parametrize("branch", BAD_BRANCHES)
def test_the_request_model_refuses_a_branch_that_is_not_a_ref(branch: str) -> None:
    with pytest.raises(ValidationError):
        InferenceRequest(model="m", prompt="p", worktree_target_branch=branch)


def test_the_request_model_accepts_ordinary_branch_names() -> None:
    req = InferenceRequest(model="m", prompt="p", worktree_target_branch="feat/x-1.2")
    assert req.worktree_target_branch == "feat/x-1.2"


@pytest.mark.anyio
@pytest.mark.parametrize("branch", BAD_BRANCHES)
async def test_create_worktree_refuses_a_branch_that_is_not_a_ref(
    calls: list[tuple[str, ...]], branch: str
) -> None:
    with pytest.raises(ValueError):
        await WorktreeManager(repo_path=".").create_worktree(branch)
    assert calls == []


@pytest.mark.anyio
async def test_a_planted_symlink_at_the_worktree_path_is_refused(
    calls: list[tuple[str, ...]], tmp_path: Path
) -> None:
    branch = "planted-symlink-test"
    path = Path(WorktreeManager.worktree_path_for(branch))
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep").write_text("x")
    path.symlink_to(victim)
    try:
        with pytest.raises(RuntimeError):
            await WorktreeManager(repo_path=".").create_worktree(branch)
        assert (victim / "keep").exists()
        assert calls == []
    finally:
        path.unlink()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="os.getuid does not exist on Windows; the production check is guarded (D23)",
)
@pytest.mark.anyio
async def test_a_directory_owned_by_someone_else_is_refused(
    calls: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The skipif says this to pytest; this branch says it to mypy, which checks the
    # file as win32 too (D23).
    if sys.platform == "win32":
        pytest.skip("os.getuid does not exist on Windows")
    branch = "foreign-owner-test"
    path = Path(WorktreeManager.worktree_path_for(branch))
    path.mkdir()
    try:
        real_uid = os.getuid()
        monkeypatch.setattr("node.core.runtime.os.getuid", lambda: real_uid + 1)
        with pytest.raises(RuntimeError):
            await WorktreeManager(repo_path=".").create_worktree(branch)
        assert calls == []
    finally:
        path.rmdir()
