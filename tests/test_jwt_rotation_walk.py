"""The key rotation in docs/OPERATING.md, walked end to end with the real tools.

`scripts/mint_token.py` makes and signs with the keys; `scheduler.main.create_app`
verifies them exactly as the deployed app does. The secondary slot holds the
INCOMING key: that is the only reading under which the secondary *signing* side
(`--kid secondary`, `SCHEDULER_JWT_PRIVATE_KEY_PATH_SECONDARY`) has a use. The
docs once said both that and the opposite.

1. Before: one key. An old token verifies.
2. `--generate-keypair --kid secondary`, deploy its public half as
   SCHEDULER_JWT_PUBLIC_KEY_SECONDARY. Old and new tokens both verify (the overlap).
3. Promote: the new pair moves into the primary slot, SECONDARY is cleared. The old
   token is refused; tokens minted under kid "secondary" still verify, because a
   kid is a hint and never an assertion.

The status checked is 503 for "authenticated, no node to dispatch to" and 401 for
"refused" -- the same reading as packages/scheduler/tests/test_jwt_key_rotation.py.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packages" / "scheduler" / "src"))

from scheduler.main import create_app  # noqa: E402

AUTHENTICATED = 503  # no node registered, so the gateway gets past auth and stops
REFUSED = 401


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("mint_token_walk", ROOT / "scripts/mint_token.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mint = _load()


def _cli(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["mint_token.py", *args])
    assert mint.main() == 0


def _status(primary: str, secondary: str | None, token: str) -> int:
    client = TestClient(create_app(jwt_public_key=primary, jwt_public_key_secondary=secondary))
    response = client.post(
        "/v1/chat/completions",
        json={"model": "llama3", "messages": [{"role": "user", "content": "hi"}]},
        headers={"Authorization": f"Bearer {token}"},
    )
    return int(response.status_code)


def test_the_documented_rotation_has_no_outage_and_retires_the_old_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = tmp_path / ".secrets"
    monkeypatch.setattr(mint, "ROOT", tmp_path)
    monkeypatch.setattr(mint, "KEY_DIR", keys)
    monkeypatch.setattr(mint, "PRIVATE_KEY", keys / "jwt_private_key.pem")
    monkeypatch.setattr(mint, "PUBLIC_KEY", keys / "jwt_public_key.pem")

    # 1. Before the rotation: one key, deployed as SCHEDULER_JWT_PUBLIC_KEY.
    _cli(monkeypatch, "--generate-keypair")
    old_public = (keys / "jwt_public_key.pem").read_text()
    old_token = mint.mint("tenant-a", "u", 1)
    assert _status(old_public, None, old_token) == AUTHENTICATED

    # 2. The incoming key, beside the old one, deployed as ..._SECONDARY.
    _cli(monkeypatch, "--generate-keypair", "--kid", "secondary")
    assert (keys / "jwt_public_key.pem").read_text() == old_public, "step 2 touched the old key"
    new_public = (keys / "jwt_public_key_secondary.pem").read_text()
    new_token = mint.mint("tenant-a", "u", 1, kid="secondary")
    assert _status(old_public, new_public, old_token) == AUTHENTICATED, "outage in the overlap"
    assert _status(old_public, new_public, new_token) == AUTHENTICATED

    # 3. Promote: move the new pair into the primary slot and clear SECONDARY.
    (keys / "jwt_private_key_secondary.pem").replace(keys / "jwt_private_key.pem")
    (keys / "jwt_public_key_secondary.pem").replace(keys / "jwt_public_key.pem")
    promoted = (keys / "jwt_public_key.pem").read_text()
    assert promoted == new_public
    assert _status(promoted, None, old_token) == REFUSED, "the retired key still verifies"
    assert _status(promoted, None, new_token) == AUTHENTICATED, "kid 'secondary' became a gate"
    assert _status(promoted, None, mint.mint("tenant-a", "u", 1)) == AUTHENTICATED
