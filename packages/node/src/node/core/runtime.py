"""Runtime isolation and workspace management module."""

import asyncio
import hashlib
import logging
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import uuid
from collections import deque
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from node.models.inference import check_branch_name

logger = logging.getLogger(__name__)


class SandboxLogBuffer:
    """In-memory ring buffer for Docker sandbox execution logs (max 1000 entries)."""

    def __init__(self, maxlen: int = 1000) -> None:
        self._buffer: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._subscribers: list[asyncio.Queue[dict[str, Any]]] = []
        self._lock = threading.Lock()

    def add_log(self, message: str, stream: str = "stdout", branch: str = "") -> None:
        timestamp = datetime.now(UTC).isoformat()
        entry = {
            "timestamp": timestamp,
            "stream": stream,
            "branch": branch,
            "message": message,
        }
        with self._lock:
            self._buffer.append(entry)

        for queue in list(self._subscribers):
            with suppress(Exception):
                queue.put_nowait(entry)

    def get_logs(self, limit: int | None = None) -> list[dict[str, Any]]:
        with self._lock:
            logs = list(self._buffer)
        if limit is not None and limit > 0:
            return logs[-limit:]
        return logs

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        # Bounded like the ring buffer. Unbounded, a client reading slower than a
        # sandbox logs grew its queue without limit (M-f2c4d9c3a3); a full queue now
        # drops new entries for that subscriber (put_nowait's QueueFull is
        # suppressed in add_log), and the buffer keeps the history.
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._buffer.maxlen or 0)
        with self._lock:
            self._subscribers.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if queue in self._subscribers:
                self._subscribers.remove(queue)


sandbox_log_buffer = SandboxLogBuffer()


# The scratch mount point INSIDE the sandbox container, a fresh tmpfs per run. It is
# not a host temp path, which is what bandit's hardcoded-tmp check is about.
_CONTAINER_TMP = "/tmp"  # nosec B108


class WorktreeManager:
    """Manages isolated git worktrees for secure runtime workspace isolation."""

    def __init__(self, repo_path: str | None = None) -> None:
        """Initialize the WorktreeManager.

        Args:
            repo_path: Path to the base git repository. If not provided,
                searches upwards from this file for a .git directory.
        """
        if repo_path is None:
            # Search upwards for a .git directory
            curr = os.path.abspath(os.path.dirname(__file__))
            while curr != os.path.dirname(curr):
                if os.path.exists(os.path.join(curr, ".git")):
                    repo_path = curr
                    break
                curr = os.path.dirname(curr)
            if repo_path is None:
                repo_path = os.getcwd()

        self.repo_path = os.path.abspath(repo_path)
        self._worktrees: dict[str, str] = {}
        self.log_buffer = sandbox_log_buffer

    # Bound on one sandboxed command. A class attribute so it can be shortened in tests.
    SANDBOX_TIMEOUT_SECONDS = 60.0

    @staticmethod
    def worktree_path_for(branch_name: str) -> str:
        """The worktree directory for a branch: readable, and unique per branch name.

        Sanitising alone mapped `feat/x` and `featx` -- and every all-symbol name --
        to one path, so creating one branch's worktree deleted another's. The digest
        of the FULL name keeps distinct branches apart.
        """
        safe_name = "".join(c for c in branch_name if c.isalnum() or c in "-_")
        digest = hashlib.sha256(branch_name.encode("utf-8")).hexdigest()[:12]
        return os.path.abspath(
            os.path.join(tempfile.gettempdir(), f"node_worktree_{safe_name}_{digest}")
        )

    async def create_worktree(self, branch_name: str) -> str:
        """Create a new git worktree checked out to the specified branch.

        Confines all repository modifications and file editing sequences
        to the generated isolated git worktree directory.

        Args:
            branch_name: Name of the git branch to check out.

        Returns:
            The absolute string path to the isolated worktree directory.

        Raises:
            RuntimeError: If any of the git shell execution commands fail.
        """
        check_branch_name(branch_name)
        worktree_path = self.worktree_path_for(branch_name)
        self._refuse_foreign_path(worktree_path)

        # Cleanup existing directory path to prevent conflicts
        if os.path.exists(worktree_path):
            await self.cleanup_worktree(branch_name)

        # Check if the branch exists locally
        proc_check = await asyncio.create_subprocess_exec(
            "git",
            "show-ref",
            "--verify",
            f"refs/heads/{branch_name}",
            cwd=self.repo_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc_check.communicate()

        if proc_check.returncode != 0:
            # Branch doesn't exist, create it dynamically
            cmd = ["git", "worktree", "add", "-b", branch_name, worktree_path]
        else:
            # Branch exists, check it out directly
            cmd = ["git", "worktree", "add", worktree_path, branch_name]

        logger.info(
            "Creating worktree for branch %s at %s with cmd %s",
            branch_name,
            worktree_path,
            cmd,
        )

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=self.repo_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _stdout, stderr = await proc.communicate()

        if proc.returncode != 0:
            err_msg = stderr.decode().strip()
            # If already exists in git worktree list but directory was deleted:
            if "already exists" in err_msg or "already registered" in err_msg:
                # Prune git worktree list and retry
                proc_prune = await asyncio.create_subprocess_exec(
                    "git",
                    "worktree",
                    "prune",
                    cwd=self.repo_path,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await proc_prune.communicate()

                # Retry the worktree add command
                proc_retry = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=self.repo_path,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _stdout_retry, stderr_retry = await proc_retry.communicate()
                if proc_retry.returncode != 0:
                    err_retry = stderr_retry.decode().strip()
                    raise RuntimeError(f"Failed to create git worktree on retry: {err_retry}")
            else:
                raise RuntimeError(f"Failed to create git worktree: {err_msg}")

        self._worktrees[branch_name] = worktree_path
        return worktree_path

    @staticmethod
    def _refuse_foreign_path(path: str) -> None:
        """Refuse a pre-existing worktree path that is a symlink or not ours.

        The path is predictable and lives in the shared temp dir, so another local
        user can create it first; using it would put our checkout -- and the code the
        sandbox then runs -- in a directory they control (audit finding M-95edac11bc).
        """
        if not os.path.lexists(path):
            return
        st = os.lstat(path)
        foreign = sys.platform != "win32" and st.st_uid != os.getuid()
        if stat.S_ISLNK(st.st_mode) or foreign:
            msg = f"worktree path {path} already exists and is a symlink or not ours"
            raise RuntimeError(msg)

    async def cleanup_worktree(self, branch_name: str) -> None:
        """Remove the git worktree and clean up the filesystem directory.

        Args:
            branch_name: Name of the git branch associated with the worktree.
        """
        worktree_path = self._worktrees.get(branch_name)
        if not worktree_path:
            worktree_path = self.worktree_path_for(branch_name)

        logger.info("Cleaning worktree for branch %s at %s", branch_name, worktree_path)

        # Remove git worktree using force
        proc_remove = await asyncio.create_subprocess_exec(
            "git",
            "worktree",
            "remove",
            "-f",
            worktree_path,
            cwd=self.repo_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc_remove.communicate()

        # Prune any stale worktree metadata
        proc_prune = await asyncio.create_subprocess_exec(
            "git",
            "worktree",
            "prune",
            cwd=self.repo_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc_prune.communicate()

        # Ensure filesystem directory is fully removed -- but never one we do not own.
        self._refuse_foreign_path(worktree_path)
        if os.path.exists(worktree_path):
            try:
                shutil.rmtree(worktree_path)
            except Exception as e:
                logger.warning(
                    "Failed to delete worktree directory %s: %s",
                    worktree_path,
                    str(e),
                )

        self._worktrees.pop(branch_name, None)

    async def execute_in_sandbox(
        self,
        branch_name: str,
        command: list[str],
        image: str = "python:3.11-slim",
    ) -> subprocess.CompletedProcess[bytes]:
        """Execute a command in a sandboxed Docker container.

        Mounts the worktree of the specified branch as a read-write volume
        mapped to /workspace inside the container. Runs with constraints:
        non-root user (if host user is not root), 512MB memory limit,
        no host network, and a strict 60 seconds timeout.

        Args:
            branch_name: Name of the git branch associated with the worktree.
            command: Command list to execute in the sandbox.
            image: Docker image name to run.

        Returns:
            subprocess.CompletedProcess containing the execution results.

        Raises:
            ValueError: If no worktree is found for the branch.
            asyncio.TimeoutError: If execution exceeds 60 seconds.
        """
        worktree_path = self._worktrees.get(branch_name)
        if not worktree_path:
            raise ValueError(f"No active worktree found for branch: {branch_name}")
        # The image sits among docker's options: "--privileged" there is a flag, not
        # an image name (audit finding M-a39af66c42).
        if not image or image.startswith("-"):
            raise ValueError(f"Refusing sandbox image {image!r}: not an image name")

        # Named, so a timeout can stop THIS container: killing the local `docker run`
        # CLI leaves the container itself running, and unnamed nothing can find it.
        container = f"pi-sandbox-{uuid.uuid4().hex[:12]}"
        docker_cmd = [
            "docker",
            "run",
            "--rm",
            "--name",
            container,
            "-v",
            f"{worktree_path}:/workspace",
            "-w",
            "/workspace",
            "--memory",
            "512m",
            "--network",
            "none",
            # Contain what runs: no capabilities, no privilege gain via setuid, a
            # bounded process count, and a read-only root with a scratch /tmp. Only
            # /workspace is writable (audit finding M-713b106587).
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "256",
            "--read-only",
            "--tmpfs",
            _CONTAINER_TMP,
        ]

        # Use non-root user matching host user's UID and GID where possible.
        # `sys.platform`, not `hasattr`: both are correct at runtime, but mypy
        # narrows the platform check and cannot narrow hasattr on a module, so
        # the hasattr form failed the type gate on Windows.
        if sys.platform != "win32":
            uid = os.getuid()
            gid = os.getgid()
            if uid != 0:
                docker_cmd.extend(["--user", f"{uid}:{gid}"])

        docker_cmd.append(image)
        docker_cmd.extend(command)

        logger.info(
            "Executing sandboxed command on branch %s with cmd: %s",
            branch_name,
            docker_cmd,
        )

        proc = await asyncio.create_subprocess_exec(
            *docker_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=self.SANDBOX_TIMEOUT_SECONDS
            )
            returncode = proc.returncode if proc.returncode is not None else 0
        except TimeoutError:
            logger.warning(
                "Sandboxed execution timed out on branch %s. Killing process...",
                branch_name,
            )
            try:
                proc.kill()
            except Exception as e:
                logger.error("Failed to kill sandboxed process: %s", str(e))
            stdout, stderr = await proc.communicate()
            # Stop and remove the container itself; --rm only fires when it exits.
            remover = await asyncio.create_subprocess_exec(
                "docker",
                "rm",
                "-f",
                container,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await remover.wait()
            if stdout:
                for line in stdout.decode("utf-8", errors="replace").splitlines():
                    if line.strip():
                        self.log_buffer.add_log(line, stream="stdout", branch=branch_name)
            if stderr:
                for line in stderr.decode("utf-8", errors="replace").splitlines():
                    if line.strip():
                        self.log_buffer.add_log(line, stream="stderr", branch=branch_name)
            self.log_buffer.add_log(
                f"Sandbox execution timed out on branch {branch_name}.",
                stream="stderr",
                branch=branch_name,
            )
            raise TimeoutError("Sandbox execution exceeded timeout limit.") from None

        if stdout:
            for line in stdout.decode("utf-8", errors="replace").splitlines():
                if line.strip():
                    self.log_buffer.add_log(line, stream="stdout", branch=branch_name)

        if stderr:
            for line in stderr.decode("utf-8", errors="replace").splitlines():
                if line.strip():
                    self.log_buffer.add_log(line, stream="stderr", branch=branch_name)

        return subprocess.CompletedProcess(
            args=docker_cmd,
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
        )
