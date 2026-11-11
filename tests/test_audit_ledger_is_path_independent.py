"""The ledger builds identically from a checkout at any path.

Tool-row ids hash `source|file|line|class`. ruff's raw output records absolute paths,
and `rel()` stripped `str(REPO)` -- the checkout the build runs in -- so from any
other path the file field kept the original checkout's prefix, every ruff id changed,
and `apply_fixes` raised KeyError on the first outcome naming one.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
LEDGER = REPO / ".remediation" / "ledger.jsonl"


def _copy_elsewhere(dest: Path) -> None:
    """HEAD's tree, with the working tree's `.remediation/` laid over it."""
    archive = dest.parent / "head.tar"
    with archive.open("wb") as fh:
        subprocess.run(["git", "archive", "HEAD"], cwd=REPO, stdout=fh, check=True)
    with tarfile.open(archive) as tar:
        tar.extractall(dest, filter="data")
    listed = subprocess.run(
        ["git", "ls-files", "-z", ".remediation"],
        cwd=REPO,
        capture_output=True,
        check=True,
    ).stdout
    for name in filter(None, listed.decode().split("\0")):
        if (REPO / name).is_file():
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / name, dest / name)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git to copy the tree")
def test_a_copy_at_another_path_builds_the_same_ledger(tmp_path: Path) -> None:
    copy = tmp_path / "a-different-checkout-name"
    copy.mkdir()
    _copy_elsewhere(copy)

    built = subprocess.run(
        [sys.executable, str(copy / ".remediation" / "scripts" / "build_ledger.py")],
        cwd=copy,
        capture_output=True,
        text=True,
        check=False,
    )
    assert built.returncode == 0, built.stderr[-2000:]

    here = LEDGER.read_text(encoding="utf-8").splitlines()
    there = (copy / ".remediation" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    ids_here = [json.loads(line)["id"] for line in here]
    ids_there = [json.loads(line)["id"] for line in there]
    missing = sorted(set(ids_here) - set(ids_there))
    assert not missing, f"{len(missing)} existing ids changed, e.g. {missing[:5]}"
    assert ids_there == ids_here
    assert there == here, "same inputs, different ledger"
    assert str(copy) not in "\n".join(there)
    assert str(REPO) not in "\n".join(there), "an absolute checkout path leaked into a row"
