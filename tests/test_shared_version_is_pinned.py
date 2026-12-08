"""Node and Scheduler pin the one `pi_shared` release in this tree.

M-7b3eb96803 / M-f56455291c: both depended on `public-intelligence-shared` with no
version, so a node image and a Scheduler image could install different releases and
disagree on how a mesh message is signed or sealed. That disagreement fails silently:
the Scheduler just stops accepting the node.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parent.parent


def _project(path: Path) -> dict[str, object]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
    assert isinstance(data, dict)
    return data


def test_both_services_pin_the_shared_version_exactly() -> None:
    shared = _project(ROOT / "packages/shared/pyproject.toml")
    for service in ("node", "scheduler"):
        deps = _project(ROOT / f"packages/{service}/pyproject.toml")["dependencies"]
        assert isinstance(deps, list)
        (req,) = [Requirement(d) for d in deps if Requirement(d).name == shared["name"]]
        assert str(req.specifier) == f"=={shared['version']}", f"{service}: {req}"
