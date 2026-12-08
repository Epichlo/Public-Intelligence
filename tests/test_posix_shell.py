"""Tests spawn bash through `posix_shell.bash()`, never by the bare name (D23).

The bare name resolved to the WSL launcher on Windows runners and failed ~25 tests
there before a line of the script under test ran. This ratchet keeps the bare form
from coming back.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent
TEST_DIRS = [REPO_ROOT / "tests", *sorted((REPO_ROOT / "packages").glob("*/tests"))]

# `["bash"` or `[ "bash",` as the first element of an argv list -- matched over the
# whole file, because `\s` spans newlines: an argv list split across lines, with
# `"bash",` alone on the line after `[`, once slipped past a line-at-a-time scan.
_BARE = re.compile(r"""\[\s*["']bash["']\s*[,\]]""")


def test_bash_resolves_to_an_absolute_path() -> None:
    assert os.path.isabs(bash())


def test_no_test_spawns_the_bare_name_bash() -> None:
    offenders = [
        f"{path.relative_to(REPO_ROOT)}:{n}"
        for d in TEST_DIRS
        for path in sorted(d.rglob("*.py"))
        if path.name != "test_posix_shell.py"
        for text in [path.read_text(encoding="utf-8")]
        for n in (text.count("\n", 0, m.start()) + 1 for m in _BARE.finditer(text))
    ]
    assert not offenders, (
        f"spawn bash via posix_shell.bash(), not the bare name (it is WSL on Windows): {offenders}"
    )
