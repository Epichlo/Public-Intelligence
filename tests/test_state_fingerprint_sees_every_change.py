"""Two different edits must never share a fingerprint.

The gate's evidence is matched to the tree by this fingerprint. `git diff HEAD`
prints only "Binary files differ" for a binary change -- and the same for any file
marked `-diff` in .gitattributes -- so two different edits to such a file gave the
same fingerprint, and evidence for one passed as evidence for the other.
Audit finding M-f6cb2b57f0.
"""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parent.parent


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "state_fingerprint_t", REPO / "scripts" / "state_fingerprint.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fp = _load()


def _repo(tmp: Path, name: str, first: bytes, attributes: str = "") -> Path:
    def git(*a: str) -> None:
        subprocess.run(["git", *a], cwd=tmp, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    if attributes:
        (tmp / ".gitattributes").write_text(attributes)
    (tmp / name).write_bytes(first)
    git("add", "-A")
    git("commit", "-qm", "base")
    return tmp


@pytest.mark.parametrize(
    ("name", "attributes"),
    [("blob.bin", ""), ("notes.txt", "notes.txt -diff\n")],
)
def test_different_edits_give_different_fingerprints(
    tmp_path: Path, name: str, attributes: str
) -> None:
    root = _repo(tmp_path, name, b"\x00\x01base", attributes)
    (root / name).write_bytes(b"\x00\x01edit one")
    one = fp.compute(root)
    (root / name).write_bytes(b"\x00\x01edit two")
    two = fp.compute(root)
    assert one != two


def test_an_external_diff_driver_cannot_blind_the_fingerprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # GIT_EXTERNAL_DIFF (or diff.external in any config) hands the diff to a program
    # whose output git then prints instead -- `true` prints nothing at all.
    root = _repo(tmp_path, "code.py", b"x = 1\n")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "true")
    (root / "code.py").write_bytes(b"x = 2\n")
    one = fp.compute(root)
    (root / "code.py").write_bytes(b"x = 3\n")
    two = fp.compute(root)
    assert one != two
