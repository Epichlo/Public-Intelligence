"""A signed mesh request cannot be re-split into a different one.

M-2b51a5239e: the body digest joined model and prompt with NUL on the claim that NUL
"cannot occur in any of the fields". JSON carries `\\u0000` happily, so model
'a\\0b' + prompt 'c' and model 'a' + prompt 'b\\0c' had one digest, and a signature
for one request verified for the other.
"""

from __future__ import annotations

import json

import pytest
from pi_shared import mesh_protocol as mp


@pytest.mark.parametrize(
    ("one", "two"),
    [
        (("a\0b", "c"), ("a", "b\0c")),
        (("a", "\0"), ("a\0", "")),
        (("a\x001", ""), ("a", "1")),
    ],
)
def test_moving_a_nul_between_fields_changes_the_digest(
    one: tuple[str, str], two: tuple[str, str]
) -> None:
    assert mp._body_digest(*one, False) != mp._body_digest(*two, False)


def test_a_re_split_request_does_not_verify() -> None:
    req = mp.build_request(node_id="n", model="a\0b", prompt="c", stream=False, token="tok")
    forged = {**req, "model": "a", "prompt": "b\0c"}
    with pytest.raises(mp.MeshRequestError):
        mp.verify_request(
            json.dumps(forged).encode(), node_id="n", token="tok", nonce_cache=mp.NonceCache()
        )


def test_the_digest_change_is_a_new_protocol_version() -> None:
    """The digest change bumps the version, so a v1 and a v2 peer refuse each other.

    The NODE refuses on the version field ("Unsupported mesh protocol version"), but
    that refusal is unsigned, so the Scheduler sees only "Mesh reply is unsigned" and
    a 502 -- it cannot trust the reply's text. tests/test_mesh_mixed_versions.py runs
    both directions.
    """
    assert mp.PROTOCOL_VERSION == 2
