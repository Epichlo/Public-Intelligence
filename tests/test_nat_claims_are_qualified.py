"""A claim that a node needs no port forwarding says it is untested across a NAT.

The design is that a node dials out and is served over that session. ROADMAP 1.5
records that no request has crossed a real NAT boundary. The Contribute page and the
quickstart both told a host "nothing needs forwarding" with no qualifier, which is
the load-bearing unproven claim stated as fact (independent verifier, e6eb4b3).

The check is per paragraph: wherever one of the documents a host or operator reads
makes the claim, the same paragraph has to say it is unproven. It reads prose, so
it can only catch the wordings listed here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

# What a host, an operator or a visitor reads. Specs, decision records and ROADMAP
# are the history of the claim, not the claim.
DOCUMENTS = [
    "README.md",
    "docs/QUICKSTART.md",
    "docs/OPERATING.md",
    "packages/node/README.md",
    "packages/scheduler/README.md",
    "packages/website/src/app/contribute/page.tsx",
    "packages/website/src/app/page.tsx",
    "packages/website/src/app/architecture/page.tsx",
    "packages/website/src/app/vision/page.tsx",
]

CLAIM = re.compile(
    r"dials? \*?out\*?"
    r"|port[- ]forward"
    r"|needs? (?:to be )?forward"
    r"|forwarding on your router"
    r"|behind (?:a )?NAT"
    r"|nothing dials in",
    re.IGNORECASE,
)

QUALIFIER = re.compile(
    r"not (?:yet )?been (?:tested|run|exercised|demonstrated|crossed)"
    r"|has never (?:been )?(?:crossed|tested|served)"
    r"|was never crossed"
    r"|no NAT (?:boundary )?was (?:ever )?crossed"
    r"|unproven|untested|UNVERIFIED",
    re.IGNORECASE,
)


def _paragraphs(text: str) -> list[str]:
    """Blank-line separated blocks, with JSX paragraphs split out, whitespace folded."""
    blocks: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        parts = re.findall(r"<p\b.*?</p>", block, flags=re.DOTALL) or [block]
        blocks.extend(" ".join(part.split()) for part in parts)
    return blocks


def unqualified_claims(text: str) -> list[str]:
    return [p for p in _paragraphs(text) if CLAIM.search(p) and not QUALIFIER.search(p)]


@pytest.mark.parametrize("path", DOCUMENTS)
def test_a_no_forwarding_claim_says_it_is_untested_across_a_nat(path: str) -> None:
    text = (REPO_ROOT / path).read_text(encoding="utf-8")

    found = unqualified_claims(text)

    assert not found, (
        f"{path} says a node needs no forwarding without saying it is untested across "
        f"a real NAT (ROADMAP 1.5):\n" + "\n".join(f"  - {p[:200]}" for p in found)
    )


def test_the_check_sees_the_sentence_the_verifier_found() -> None:
    """The check can fail: these are the two sentences as they were at e6eb4b3."""
    page = (
        "<p>someone you know operates a coordinator, and you add your machine to it. "
        "Your\n node dials out, so nothing needs forwarding on your router.</p>"
    )
    quickstart = "x\n\nThe node dials out;\nnothing needs to be forwarded to it.\n\ny"

    assert unqualified_claims(page)
    assert unqualified_claims(quickstart)


def test_a_qualified_claim_passes() -> None:
    text = (
        "The node dials out, so by design nothing is forwarded to it. That has not "
        "been tested across a real home NAT."
    )

    assert not unqualified_claims(text)


WEBSITE_APP = REPO_ROOT / "packages" / "website" / "src" / "app"


def test_no_page_calls_the_distributed_infrastructure_realized() -> None:
    """ROADMAP 3.6 removed this sentence from the landing page; two pages kept it."""
    offenders = [
        str(page.relative_to(REPO_ROOT))
        for page in sorted(WEBSITE_APP.rglob("page.tsx"))
        if re.search(r"realized\s+distributed", page.read_text(encoding="utf-8"))
    ]

    assert not offenders, f"these pages call the distributed infrastructure realized: {offenders}"


def test_the_architecture_page_says_split_inference_is_not_built() -> None:
    """The page draws layer sharding, which ROADMAP cuts from v1 and the gateway 501s."""
    text = (WEBSITE_APP / "architecture" / "page.tsx").read_text(encoding="utf-8")
    paragraphs = [p for p in _paragraphs(text) if "Model layer partitioning" in p]

    assert paragraphs, "the split-inference paragraph moved; update this test"
    assert all("not implemented" in p for p in paragraphs)
