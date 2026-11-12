"""scripts/mint_token.py can hold two keys at once, so rotation is not an outage.

- M-0fa818d3f4: rotation meant `--generate-keypair --force`, which overwrote the only
  private key, so the old and new keys could never both exist.
- M-fa45a6f4a2: `--kid secondary` changed the header label only; the token was still
  signed with the primary key, and no secondary key could be generated or loaded.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import jwt
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packages" / "scheduler" / "src"))


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "mint_token_rotation", ROOT / "scripts/mint_token.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mint = _load()


@pytest.fixture
def secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    keys = tmp_path / ".secrets"
    monkeypatch.setattr(mint, "ROOT", tmp_path)
    monkeypatch.setattr(mint, "KEY_DIR", keys)
    monkeypatch.setattr(mint, "PRIVATE_KEY", keys / "jwt_private_key.pem")
    monkeypatch.setattr(mint, "PUBLIC_KEY", keys / "jwt_public_key.pem")
    return keys


def test_a_secondary_key_is_generated_beside_the_primary(secrets: Path) -> None:
    mint.generate_keypair()
    primary = (secrets / "jwt_private_key.pem").read_bytes()
    mint.generate_keypair(kid="secondary")  # no --force: the primary is not touched
    assert (secrets / "jwt_private_key.pem").read_bytes() == primary
    assert (secrets / "jwt_private_key_secondary.pem").exists()
    assert (secrets / "jwt_public_key_secondary.pem").exists()


def test_a_secondary_token_is_signed_with_the_secondary_key(secrets: Path) -> None:
    mint.generate_keypair()
    mint.generate_keypair(kid="secondary")
    token = mint.mint("t", "s", 1, kid="secondary")
    assert jwt.get_unverified_header(token)["kid"] == "secondary"
    secondary_pub = (secrets / "jwt_public_key_secondary.pem").read_text()
    primary_pub = (secrets / "jwt_public_key.pem").read_text()
    claims = jwt.decode(
        token,
        secondary_pub,
        algorithms=["RS256"],
        audience=mint.JWT_AUDIENCE,
        issuer=mint.JWT_ISSUER,
    )
    assert claims["tenant_id"] == "t"
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(
            token,
            primary_pub,
            algorithms=["RS256"],
            audience=mint.JWT_AUDIENCE,
            issuer=mint.JWT_ISSUER,
        )


def test_minting_for_a_kid_with_no_key_refuses(secrets: Path) -> None:
    mint.generate_keypair()
    with pytest.raises(SystemExit):
        mint.mint("t", "s", 1, kid="secondary")


def test_the_cli_generates_into_the_slot_kid_names(
    secrets: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--generate-keypair --kid secondary` from the command line, not the function.

    The tests above call generate_keypair() directly, so main() could drop `--kid`
    on the floor and they would all pass while the CLI wrote the primary slot.
    """
    monkeypatch.setattr(sys, "argv", ["mint_token.py", "--generate-keypair", "--kid", "secondary"])
    assert mint.main() == 0
    assert (secrets / "jwt_private_key_secondary.pem").exists()
    assert (secrets / "jwt_public_key_secondary.pem").exists()
    assert not (secrets / "jwt_private_key.pem").exists(), "the CLI wrote the primary slot"
