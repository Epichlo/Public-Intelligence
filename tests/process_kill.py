"""Kill a process by pid on any platform, for test cleanup.

`os.kill(pid, signal.SIGKILL)` does not type-check on Windows, where `signal` has no
SIGKILL, and the gate type-checks the tests as win32 too (D23). psutil's `kill()` is
SIGKILL on POSIX and TerminateProcess on Windows.
"""

from __future__ import annotations

import contextlib

import psutil


def kill_hard(pid: int) -> None:
    """Kill `pid` outright; a pid that is already gone is not an error."""
    with contextlib.suppress(psutil.NoSuchProcess):
        psutil.Process(pid).kill()
