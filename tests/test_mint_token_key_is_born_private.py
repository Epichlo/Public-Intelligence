"""The JWT signing key is never on disk with a mode other users can read.

`generate_keypair` wrote the PEM with the process umask (commonly 0644) and only then
chmod'ed it to 0600, so for a window the private key was world-readable, and a
`--force` rotation over an existing 0644 file kept that mode until the chmod.
Audit finding M-634d528c2a.
"""

from __future__ import annotations

import importlib.util
import os
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "mint_token_mode", REPO_ROOT / "scripts" / "mint_token.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["mint_token_mode"] = module
    spec.loader.exec_module(module)
    return module


mint = _load()


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def key_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(mint, "ROOT", tmp_path)
    monkeypatch.setattr(mint, "KEY_DIR", tmp_path / ".secrets")
    monkeypatch.setattr(mint, "PRIVATE_KEY", tmp_path / ".secrets" / "jwt_private_key.pem")
    monkeypatch.setattr(mint, "PUBLIC_KEY", tmp_path / ".secrets" / "jwt_public_key.pem")
    previous = os.umask(0o022)
    yield tmp_path / ".secrets" / "jwt_private_key.pem"
    os.umask(previous)


def _watch_modes(monkeypatch: pytest.MonkeyPatch, private_key: Path) -> list[int]:
    """Record the private key's mode at every chmod, i.e. before the fix-up lands."""
    seen: list[int] = []
    real_chmod = Path.chmod

    def chmod(self: Path, mode: int, **kwargs: Any) -> None:
        if self == private_key and self.exists():
            seen.append(_mode(self))
        real_chmod(self, mode, **kwargs)

    monkeypatch.setattr(Path, "chmod", chmod)
    return seen


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_a_fresh_private_key_is_never_readable_by_others(
    key_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _watch_modes(monkeypatch, key_paths)
    mint.generate_keypair()
    assert _mode(key_paths) == 0o600
    assert all(m == 0o600 for m in seen), f"the key existed with mode {[oct(m) for m in seen]}"


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_a_forced_rotation_does_not_inherit_a_readable_mode(
    key_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_paths.parent.mkdir(parents=True)
    key_paths.write_bytes(b"old key")
    key_paths.chmod(0o644)
    seen = _watch_modes(monkeypatch, key_paths)
    mint.generate_keypair(force=True)
    assert _mode(key_paths) == 0o600
    assert b"old key" not in key_paths.read_bytes()
    assert all(m == 0o600 for m in seen), f"the key existed with mode {[oct(m) for m in seen]}"
