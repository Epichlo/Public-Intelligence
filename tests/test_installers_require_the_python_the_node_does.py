"""Both installers refuse a Python the node package cannot install on.

`packages/node/pyproject.toml` declares `requires-python = ">=3.11"`, but install.sh
and install.ps1 both accepted 3.10 (M-2b652be0c2, M-696f42532e): on a 3.10 host the
installer reported "Python version 3.10 verified" and the failure came later, from
inside pip. The floor is read from the package metadata, so the next bump of
`requires-python` fails this test until both installers follow it.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _node_floor() -> int:
    meta = tomllib.loads((REPO / "packages/node/pyproject.toml").read_text(encoding="utf-8"))
    m = re.fullmatch(r">=\s*3\.(\d+)", meta["project"]["requires-python"])
    assert m, meta["project"]["requires-python"]
    return int(m.group(1))


def test_install_sh_refuses_below_the_package_floor() -> None:
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    m = re.search(r'\[\[ "\$PY_MINOR" -lt (\d+) \]\]', text)
    assert m, "install.sh no longer compares PY_MINOR; this test is checking nothing"
    floor = _node_floor()
    assert int(m.group(1)) == floor
    assert f"Python >= 3.{floor}" in text
    assert not re.search(rf"Python >= 3\.(?!{floor}\b)\d+", text)


def test_install_ps1_refuses_below_the_package_floor() -> None:
    text = (REPO / "install.ps1").read_text(encoding="utf-8")
    m = re.search(r"\[int\]\$Matches\[1\] -ge (\d+)", text)
    assert m, "install.ps1 no longer compares the minor version; this test is checking nothing"
    floor = _node_floor()
    assert int(m.group(1)) == floor
    assert f"Python 3.{floor}+ is required" in text
