"""The Scheduler declares the PyJWT major version its code is written against.

M-fab53a6d8e: packages/scheduler/pyproject.toml said bare `pyjwt`. PyJWT 1.x
`jwt.encode` returns bytes, so scripts/mint_token.py would print `b'eyJ...'` -- not
a usable bearer token -- and ingress's `jwt.decode(..., algorithms=...)` call shape
is the 2.x API. Any release a resolver could pick must be 2.x.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from packaging.requirements import Requirement

REPO_ROOT = Path(__file__).resolve().parent.parent


def _pyjwt() -> Requirement:
    data = tomllib.loads((REPO_ROOT / "packages/scheduler/pyproject.toml").read_text("utf-8"))
    found = [Requirement(d) for d in data["project"]["dependencies"]]
    (req,) = [r for r in found if r.name.lower() == "pyjwt"]
    return req


def test_no_pyjwt_1x_release_satisfies_the_requirement() -> None:
    spec = _pyjwt().specifier
    for version in ("1.7.1", "1.0.0", "0.4.3"):
        assert not spec.contains(version), f"{spec!r} admits PyJWT {version}"


def test_the_installed_pyjwt_satisfies_it_and_mints_a_str() -> None:
    import jwt

    assert _pyjwt().specifier.contains(jwt.__version__), jwt.__version__
    assert isinstance(jwt.encode({"sub": "x"}, "k" * 32, algorithm="HS256"), str)
