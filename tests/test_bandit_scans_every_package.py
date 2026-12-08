"""The gate's bandit step scans every shipped Python package.

`pi_shared` (packages/shared/src) runs inside both services -- mesh auth and the mesh
protocol -- and the bandit step still listed only node and scheduler, the list it had
before packages/shared existed (found from M-c7877ecd8d).
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _bandit_targets() -> list[str]:
    text = (REPO / "scripts" / "verify.sh").read_text(encoding="utf-8")
    joined = text.replace("\\\n", " ")
    lines = [ln for ln in joined.splitlines() if re.match(r'\s*run_step "bandit"', ln)]
    assert len(lines) == 1, lines
    argv = shlex.split(lines[0])
    after = argv[argv.index("-r") + 1 :]
    return [a for a in after if not a.startswith("-") and a != "tests"]


def test_every_python_package_src_is_scanned() -> None:
    shipped = sorted(
        f"./{p.parent.relative_to(REPO).as_posix()}/src"
        for p in (REPO / "packages").glob("*/pyproject.toml")
        if (p.parent / "src").is_dir()
    )
    assert shipped, "found no Python packages; this test is checking nothing"
    targets = _bandit_targets()
    missing = [s for s in shipped if s not in targets]
    assert not missing, f"bandit does not scan {missing}"
