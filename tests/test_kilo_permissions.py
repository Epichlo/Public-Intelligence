"""kilo.json's deny rules must actually deny.

Kilo uses opencode's permission model, where "the last matching rule wins"
(opencode.ai/docs/permissions). The edit map ended with "**": "allow", which matches
every path and so overrode every deny above it: .env, keys and zones/verified were
all editable. Reads had no denies at all. Audit findings M-f856ecf98c, M-8612774621.
"""

import json
from pathlib import Path

PERMISSION = json.loads(
    (Path(__file__).resolve().parent.parent / "kilo.json").read_text(encoding="utf-8")
)["permission"]
SECRETS = (".env", ".env.*", "*.pem", ".secrets/**")


def _catch_all_is_first(rules: dict[str, str]) -> bool:
    keys = list(rules)
    catch = [k for k in keys if k in ("*", "**")]
    return not catch or keys.index(catch[0]) == 0


def test_edit_catch_all_comes_first_so_denies_win() -> None:
    assert _catch_all_is_first(PERMISSION["edit"])
    for pattern in (*SECRETS, "zones/verified/**", ".claude/hooks/**"):
        assert PERMISSION["edit"][pattern] == "deny"


def test_secrets_cannot_be_read() -> None:
    read = PERMISSION["read"]
    assert isinstance(read, dict) and _catch_all_is_first(read)
    for pattern in SECRETS:
        assert read[pattern] == "deny"
