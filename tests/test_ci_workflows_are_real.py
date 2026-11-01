"""CI must check the commit being pushed, and every workflow file must be one that runs.

- The fresh-clone job cloned the default branch, so on a feature branch or a PR it
  tested main, not the change. Audit finding M-a94decee68.
- packages/*/.github/workflows/ci.yml are leftovers from before the monorepo
  migration. GitHub reads workflows only at the repository root, so they have never
  run, while reading as though they guard their package. Audit finding M-73f602600b.
"""

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_no_workflow_lives_where_github_never_reads_it() -> None:
    stray = sorted(p.relative_to(REPO) for p in (REPO / "packages").glob("*/.github/workflows/*"))
    assert stray == []


def test_fresh_clone_checks_out_the_commit_under_test() -> None:
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = ci.split("fresh-clone:", 1)[1].split("\n  ", 1)[1]
    assert 'git checkout --detach "${GITHUB_SHA}"' in job
