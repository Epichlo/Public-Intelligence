"""A document a person reads never presents a cut feature as built.

ROADMAP "Deliberately not in v1" cuts layer sharding, split inference, FP8
activation compression, speculative decoding, KV-cache checkpointing and Raft
consensus; D5 quarantines Raft in `experimental/`, unexercised. The website's
Roadmap page still listed "consensus, and pipeline model-layer sharding" under
Completed Milestones (independent verifier, 92302ee), and the per-package status
files said the same.

`tests/test_nat_claims_are_qualified.py` named its documents by hand, which is how
the Roadmap page was missed. This one finds them: every website source file and
every tracked Markdown file that is not a record of history. The rule is per
paragraph and deliberately blunt: a paragraph that mentions a cut feature at all
has to say, in the same paragraph, that it is not part of v1. It reads prose, so
it catches the wordings listed here and no others.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

# Records of what was decided, found or said at the time. They quote the claims in
# order to refute them, or log what an earlier agent reported; rewriting them would
# falsify the record. Everything else tracked is read as current.
HISTORY_DIRS = (
    "specs/",
    "docs/decisions/",
    "docs/historical/",
    "docs/review/",
    "experimental/",
    "zones/",
    ".remediation/",
    ".agents/",
    ".claude/",
    ".github/",
)
HISTORY_FILES = {
    "ROADMAP.md": "the plan of record; lists the cut and each false claim it removed",
    "STATUS.md": "generated",
    "VERIFY.md": "the checklist and its dated verdicts",
    "CLAUDE.md": "agent instructions; says the path is not implemented",
    "ORIGINAL_REQUEST.md": "the request as it was made",
    "TEST_READY.md": "a dated hand-off note",
    "docs/PREMISES.md": "the desk review that quotes the claims it refutes",
    "docs/CLAUDE_CODE_ARCHITECTURE.md": "about the agent tooling, not the product",
    "packages/website/.aider.chat.history.md": "a chat transcript",
}
# Agent work logs. Each entry is what an agent reported on its date, cut features
# included, so they are not rewritten; each must open with a notice saying so.
WORK_LOGS = ["AGENTS.md", "packages/node/AGENTS.md", "packages/scheduler/AGENTS.md"]
LOG_NOTICE = re.compile(r"not implemented.{0,400}ROADMAP\.md", re.DOTALL)

TOPIC = re.compile(
    r"shard"
    r"|split[- ]inference"
    r"|split[- ]stage"
    r"|layer partition"
    r"|distributed inference"
    r"|\bFP8\b"
    r"|activation compression"
    r"|\braft"
    r"|consensus"
    r"|speculative (?:decod|WAN|execution|candidate|pipeline|FP8)"
    r"|KV[- ]?cache"
    r"|checkpointing"
    r"|restitch",
    re.IGNORECASE,
)

NOT_IN_V1 = re.compile(
    r"not implemented"
    r"|not (?:been )?built"
    r"|never (?:existed|built|implemented|assigns)"
    r"|not (?:a )?part of v1"
    r"|not in v1"
    r"|cut from v1"
    r"|cut features?"
    r"|out of v1"
    r"|quarantined"
    r"|unexercised"
    r"|not shipped"
    r"|is not (?:used|exercised|mounted|wired)"
    r"|\b501\b",
    re.IGNORECASE,
)

_LIST_ITEM = re.compile(r"^\s*(?:[-*+] |\d+\. |\[[ xX]\] |\|)")
_TOP_LEVEL = re.compile(r"^(?=(?:export |async |default )*(?:function|const|class) )", re.MULTILINE)


def _fold(text: str) -> str:
    return " ".join(text.split())


def markdown_units(text: str) -> list[str]:
    """Paragraphs, with each list item, checklist line and table row on its own."""
    units: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        current: list[str] = []
        for line in block.splitlines():
            if _LIST_ITEM.match(line) and current:
                units.append(_fold("\n".join(current)))
                current = []
            current.append(line)
        if current:
            units.append(_fold("\n".join(current)))
    return units


def tsx_units(text: str) -> list[str]:
    """Each `<p>` on its own; what is left of each top-level declaration as one unit.

    Comments are dropped first: a reader of the page never sees them.
    """
    text = re.sub(r"\{/\*.*?\*/\}|/\*.*?\*/", "", text, flags=re.DOTALL)
    text = re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)
    units: list[str] = []
    for declaration in _TOP_LEVEL.split(text):
        units.extend(_fold(p) for p in re.findall(r"<p\b.*?</p>", declaration, flags=re.DOTALL))
        units.append(_fold(re.sub(r"<p\b.*?</p>", "", declaration, flags=re.DOTALL)))
    return units


def unqualified_mentions(path: str, text: str) -> list[str]:
    units = markdown_units(text) if path.endswith(".md") else tsx_units(text)
    return [u for u in units if TOPIC.search(u) and not NOT_IN_V1.search(u)]


def _tracked(*patterns: str) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--", *patterns],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(line for line in out.splitlines() if line)


def documents() -> list[str]:
    found = []
    for path in _tracked("*.md", "packages/website/src/*.tsx", "packages/website/src/*.ts"):
        if path.startswith(HISTORY_DIRS) or path in HISTORY_FILES or path in WORK_LOGS:
            continue
        if re.search(r"\.test\.tsx?$", path):
            continue
        found.append(path)
    return found


DOCUMENTS = documents()


def test_the_scan_finds_the_pages_nobody_listed() -> None:
    """The list is discovered. These are the ones a hand-written list left out."""
    assert "packages/website/src/app/roadmap/page.tsx" in DOCUMENTS
    assert "packages/website/src/components/architecture-diagrams.tsx" in DOCUMENTS
    assert "packages/node/docs/STATUS.md" in DOCUMENTS
    assert "README.md" in DOCUMENTS
    website_pages = [d for d in DOCUMENTS if d.endswith("page.tsx")]
    on_disk = sorted((REPO_ROOT / "packages/website/src/app").rglob("page.tsx"))
    assert len(website_pages) == len(on_disk) >= 9


@pytest.mark.parametrize("path", DOCUMENTS)
def test_a_cut_feature_is_never_mentioned_without_saying_it_is_not_in_v1(path: str) -> None:
    text = (REPO_ROOT / path).read_text(encoding="utf-8")

    found = unqualified_mentions(path, text)

    assert not found, (
        f"{path} mentions a feature ROADMAP cuts from v1 without saying, in the same "
        f"paragraph, that it is not implemented:\n" + "\n".join(f"  - {u[:240]}" for u in found)
    )


@pytest.mark.parametrize("path", WORK_LOGS)
def test_an_agent_work_log_opens_by_saying_its_entries_are_not_the_status(path: str) -> None:
    head = (REPO_ROOT / path).read_text(encoding="utf-8")[:1500]

    assert LOG_NOTICE.search(head), (
        f"{path} logs cut features as 'realized' and must open with a notice that they "
        f"are not implemented and that ROADMAP.md is the status"
    )


def test_the_check_sees_the_sentence_the_verifier_found() -> None:
    """The check can fail: this is the Roadmap page's paragraph as it was at 92302ee."""
    page = (
        "export default function RoadmapPage() {\n  return (\n"
        '    <p className="text-sm">\n'
        "      Established the organization, documentation, Website, Scheduler,\n"
        "      Node runtime, WAN networking, telemetry, consensus, and pipeline\n"
        "      model-layer sharding.\n    </p>\n  );\n}\n"
    )
    status = (
        "- [x] Runtime (Phase 7)\n- [x] Pipeline Parallelism & Model Layer Sharding (Phase 4)\n"
    )

    assert unqualified_mentions("page.tsx", page)
    assert unqualified_mentions("STATUS.md", status)


def test_a_qualifier_in_the_next_paragraph_does_not_count() -> None:
    page = "<p>Speculative FP8 WAN execution is supported.</p>\n<p>Split inference is not implemented.</p>"
    doc = "- [x] Raft consensus\n- [ ] Split inference: cut from v1\n"

    assert len(unqualified_mentions("page.tsx", page)) == 1
    assert len(unqualified_mentions("x.md", doc)) == 1


def test_a_qualified_mention_passes() -> None:
    text = "Split inference and Raft consensus are cut from v1; the gateway answers 501."

    assert not unqualified_mentions("x.md", text)
    assert not unqualified_mentions("page.tsx", f"<p>{text}</p>")
