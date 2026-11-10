"""Every Scheduler URL the repo ships must pass the node's D12 https rule.

Decision D12 refuses plain http:// to a non-local Scheduler at config validation. A
default that fails it would stop a fresh install or a compose stack from starting, so
the shipped values are read from the files themselves rather than restated here.
"""

import re
from pathlib import Path

import pytest
from node.core.configuration import Settings

REPO = Path(__file__).resolve().parent.parent


def _shipped_urls() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for compose in sorted(REPO.glob("docker-compose*.yml")):
        for url in re.findall(r"NODE_SCHEDULER_URL=([^\s\"']+)", compose.read_text()):
            found.append((compose.name, url))
    sh = re.search(
        r'SCHEDULER_URL="\$\{SCHEDULER_URL:-([^}]+)\}"', (REPO / "install.sh").read_text()
    )
    ps = re.search(r'else \{ "(http[^"]+)" \}', (REPO / "install.ps1").read_text())
    assert sh and ps, "installer default Scheduler URL not found; update this test"
    found += [("install.sh", sh.group(1)), ("install.ps1", ps.group(1))]
    return found


SHIPPED = _shipped_urls()


def test_the_shipped_urls_were_found() -> None:
    assert any(where.startswith("docker-compose") for where, _ in SHIPPED)


@pytest.mark.parametrize(("where", "url"), SHIPPED)
def test_a_shipped_scheduler_url_validates(where: str, url: str) -> None:
    assert Settings(scheduler_url=url).scheduler_url == url
