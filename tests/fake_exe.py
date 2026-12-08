"""A stand-in executable that runs on POSIX and on Windows (D23).

The fakes these tests used were `#!/bin/sh` scripts. Windows cannot execute one, and
its `shutil.which` only finds names with a PATHEXT extension, so on Windows the fake
was never found at all. A test asserting "this blocks" then passed for the wrong
reason (no git anywhere), and one asserting a git error's text failed. The bodies are
now Python, run by this interpreter:

- POSIX: `bindir/NAME`, an executable script whose shebang is this interpreter.
- Windows: `bindir/NAME.py` behind `bindir/NAME.cmd`, which `shutil.which` finds through
  PATHEXT and CreateProcess runs via cmd.exe. That wrapper is one more process in the
  tree; code that must end a whole tree (`state_fingerprint._kill_tree`) has to end it.

Inside a body, `SELF` is `bindir/NAME` on both platforms, so `SELF.with_name(SELF.name +
".ran")` names the same marker file either way.
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

_PRELUDE = (
    "import subprocess, sys, time\n"
    "from pathlib import Path\n"
    "SELF = Path(__file__).with_suffix('')\n"
)


def write_fake(bindir: Path, name: str, body: str) -> Path:
    """Write a fake `name` into `bindir` (created if missing) that runs Python `body`.

    Returns `bindir`, the directory to make trusted or put on PATH.
    """
    bindir.mkdir(parents=True, exist_ok=True)
    source = _PRELUDE + textwrap.dedent(body)
    if sys.platform == "win32":
        (bindir / f"{name}.py").write_text(source, encoding="utf-8")
        (bindir / f"{name}.cmd").write_text(
            f'@"{sys.executable}" "%~dp0{name}.py" %*\r\n@exit /b %ERRORLEVEL%\r\n',
            encoding="utf-8",
            newline="",
        )
    else:
        script = bindir / name
        script.write_text(f"#!{sys.executable}\n{source}", encoding="utf-8")
        script.chmod(0o755)
    return bindir
