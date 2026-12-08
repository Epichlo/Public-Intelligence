"""The bash a test runs: found on PATH, never by the bare name (D23).

On Windows, a bare-name `subprocess.run` of bash asks CreateProcess to find `bash`, and
CreateProcess searches System32 before PATH. There it finds the WSL launcher, which
fails on a runner with no Linux distribution installed ("Windows Subsystem for Linux
has no installed distributions"), so every such test failed before running a line of
the script. `shutil.which` searches PATH and finds Git Bash, the shell
`scripts/verify.sh` itself runs under on Windows CI. On Linux and macOS both lookups
give the same bash.
"""

from __future__ import annotations

import shutil


def bash() -> str:
    """Absolute path of the bash on PATH. Raises rather than guessing when there is none."""
    found = shutil.which("bash")
    if found is None:
        raise RuntimeError("no bash on PATH; these tests drive bash scripts")
    return found
