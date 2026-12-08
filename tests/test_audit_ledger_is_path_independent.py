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


def test_the_scan_root_is_a_posix_path_on_windows_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """D23: ruff recorded POSIX paths, so their common root is computed as POSIX.

    `os.path.commonpath` on Windows is `ntpath.commonpath`, which turns
    `/home/u/repo/a.py` into `\\home\\u\\repo`. No recorded path starts with that, so
    `rel()` stripped nothing, every tool-row id changed and the build raised KeyError.
    """
    import importlib.util
    import ntpath
    import os
    import posixpath
    import types

    spec = importlib.util.spec_from_file_location(
        "build_ledger_t", REPO / ".remediation" / "scripts" / "build_ledger.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    raw = json.loads(
        (REPO / ".remediation" / "raw" / "ruff-extended.json").read_text(encoding="utf-8")
    )
    absolute = [i["filename"] for i in raw if i["filename"].startswith("/")]
    assert absolute, "the recorded sweep has absolute paths; otherwise this proves nothing"
    expected = posixpath.commonpath(absolute)

    # Whatever `os` the builder sees is Windows' (raising=False: it may not import os).
    windows_os = types.SimpleNamespace(**{**vars(os), "path": ntpath})
    monkeypatch.setattr(module, "os", windows_os, raising=False)
    assert module._scan_root() == expected
