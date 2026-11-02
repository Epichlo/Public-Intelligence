"""Worktree paths must not collide; a timed-out sandbox must not leave its container.

- `feat/x` and `featx` sanitised to the same path, so creating one deleted the
  other's worktree. Audit finding M-56d21bc3f4.
- On timeout only the local `docker run` CLI was killed. The container kept running,
  unnamed, so nothing could find it to stop it. Audit finding M-e30f222fbc.

WorktreeManager has no caller in node's source today; these fix the code it ships.
"""

import asyncio
from typing import Any

import pytest

from node.core import runtime
from node.core.runtime import WorktreeManager


@pytest.mark.parametrize(("a", "b"), [("feat/x", "featx"), ("a.b", "ab"), ("!!!", "???")])
def test_distinct_branches_get_distinct_worktree_paths(a: str, b: str) -> None:
    assert WorktreeManager.worktree_path_for(a) != WorktreeManager.worktree_path_for(b)


def test_the_same_branch_maps_to_the_same_path() -> None:
    assert WorktreeManager.worktree_path_for("feat/x") == WorktreeManager.worktree_path_for(
        "feat/x"
    )


@pytest.mark.anyio
async def test_a_timed_out_sandbox_removes_its_container(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    class Proc:
        returncode = None

        def __init__(self, args: tuple[str, ...]) -> None:
            self.args = args

        async def communicate(self) -> tuple[bytes, bytes]:
            if self.args[:2] == ("docker", "run") and not getattr(self, "killed", False):
                await asyncio.Event().wait()
            return b"", b""

        async def wait(self) -> int:
            return 0

        def kill(self) -> None:
            self.killed = True

    async def fake_exec(*args: str, **kwargs: Any) -> Proc:
        calls.append(args)
        return Proc(args)

    monkeypatch.setattr(runtime.asyncio, "create_subprocess_exec", fake_exec)
    manager = WorktreeManager(repo_path=".")
    manager._worktrees["b"] = "/tmp/wt-b"
    monkeypatch.setattr(WorktreeManager, "SANDBOX_TIMEOUT_SECONDS", 0.05)

    with pytest.raises(TimeoutError):
        await manager.execute_in_sandbox("b", ["sleep", "999"], image="alpine")

    run = next(c for c in calls if c[:2] == ("docker", "run"))
    name = run[run.index("--name") + 1]
    assert ("docker", "rm", "-f", name) in calls
