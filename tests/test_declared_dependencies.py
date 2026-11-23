"""Every third-party module a package imports must be in its `dependencies`.

The root `.venv` installs both packages together, so an import satisfied by the
*other* package's dependency tree resolves fine in development and in every test
suite. It does not resolve for a host who installs one package on its own.

That is not hypothetical. `node/api/auth.py` imported `structlog` while
`packages/node/pyproject.toml` did not declare it -- the scheduler declares it, so
the shared venv always had it. 280 node tests passed. A real `pip install -e
packages/node` into a clean venv produced a node that raised
`ModuleNotFoundError: No module named 'structlog'` on `import node.main`. Found by
`scripts/verify_install.sh` on its first real run; this test is the cheap ratchet
that keeps it from recurring without paying for a full install.

See specs/installer-actually-installs.md.
"""

import ast
import re
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STDLIB = set(sys.stdlib_module_names)

# Import name -> distribution name, where they differ.
DISTRIBUTION_NAME = {
    "zenoh": "eclipse-zenoh",
    "dotenv": "python-dotenv",
    "jwt": "pyjwt",
    "pydantic_settings": "pydantic-settings",
    "yaml": "pyyaml",
    # ROADMAP C8. Imported as `pi_shared`, distributed as this.
    "pi_shared": "public-intelligence-shared",
}

# First-party: a package's OWN import name, never a declared dependency. `shared` and
# `src` used to be listed too -- in-tree copies the monorepo migration left behind,
# gone since ROADMAP C8. Only the package itself is exempt: one set for both let
# `import scheduler` inside node pass undeclared (M-0658e26608), and the node must not
# import scheduler internals at all (.claude/rules/node.md).
FIRST_PARTY = {"node": {"node"}, "scheduler": {"scheduler"}}


def _canonical(name: str) -> str:
    """PEP 503: case-insensitive, and runs of `-`, `_` and `.` are one `-`."""
    return re.sub(r"[-_.]+", "-", name).lower()


def declared_dependencies(package: str) -> set[str]:
    """Distribution names in a package's `[project].dependencies`.

    Parsed with `tomllib` rather than by splitting text. A hand-rolled parser
    written for this check split on `]` and silently truncated the scheduler's list
    at `uvicorn[standard]`, reporting six false positives -- so the real state was
    briefly hidden behind a broken measurement of it.
    """
    data = tomllib.loads(
        (REPO_ROOT / "packages" / package / "pyproject.toml").read_text(encoding="utf-8")
    )
    # The name ends at the first character a PEP 508 name cannot contain: a version
    # operator (incl. ~= and !=), an extra, a marker, a URL or whitespace. Splitting on
    # > < = [ only left `foo~` and `pkg @ file:...` (M-c3cb790323), and names were not
    # PEP 503-normalised (M-449d33742d).
    return {
        _canonical(re.split(r"[\s<>=!~;\[@(]", spec.strip(), maxsplit=1)[0])
        for spec in data["project"]["dependencies"]
    }


def imported_modules(package: str) -> dict[str, str]:
    """Third-party top-level modules imported under a package's `src`, with a site.

    Only absolute imports at module scope or inside functions -- both matter, since
    a function-level import still fails at call time on a host that lacks it.
    """
    found: dict[str, str] = {}
    # A moved or missing src/ would yield no files and an empty result, which the
    # caller's `not undeclared` reads as a pass (M-7f05a67557).
    sources = sorted((REPO_ROOT / "packages" / package / "src").rglob("*.py"))
    assert sources, f"no Python files under packages/{package}/src; nothing was checked"
    for path in sources:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            # `lineno` is read inside the isinstance branches rather than after them:
            # ast.walk is typed as yielding the base `ast.AST`, which has no lineno,
            # and only Import/ImportFrom ever reach the read. Narrowing here is what
            # makes this file type-check -- it was the one real error mypy found when
            # ROADMAP C7 pointed it at tests/ for the first time.
            lineno = 0
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
                lineno = node.lineno
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
                lineno = node.lineno
            for name in names:
                if name in STDLIB or name in FIRST_PARTY[package]:
                    continue
                found.setdefault(name, f"{path.relative_to(REPO_ROOT)}:{lineno}")
    return found


@pytest.mark.parametrize("package", ["node", "scheduler"])
def test_every_imported_third_party_module_is_declared(package: str) -> None:
    """A package installed on its own must be able to import itself."""
    declared = declared_dependencies(package)
    imported = imported_modules(package)
    # An empty scan reads as a clean one (M-2642cf1c27). Every package imports at
    # least its web framework, so finding nothing means the scan broke.
    assert imported, f"no third-party import found under packages/{package}/src"
    undeclared = {
        name: site
        for name, site in imported.items()
        if _canonical(DISTRIBUTION_NAME.get(name, name)) not in declared
    }

    assert not undeclared, (
        f"packages/{package} imports modules it does not declare as dependencies. "
        f"These resolve in the shared dev venv and will not resolve for a host who "
        f"installs this package alone: {undeclared}"
    )
