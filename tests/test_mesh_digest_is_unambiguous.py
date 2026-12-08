"""A signed mesh request cannot be re-split into a different one.

M-2b51a5239e: the body digest joined model and prompt with NUL on the claim that NUL
"cannot occur in any of the fields". JSON carries `\\u0000` happily, so model
'a\\0b' + prompt 'c' and model 'a' + prompt 'b\\0c' had one digest, and a signature
for one request verified for the other.
"""

from __future__ import annotations

import json
import math
from typing import Any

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
    assert mp.PROTOCOL_VERSION == 4


def test_max_tokens_is_signed() -> None:
    """PROTOCOL_VERSION 3: a mesh peer cannot strip, add or raise the generation cap."""
    req = mp.build_request(
        node_id="n", model="m", prompt="p", stream=False, token="tok", max_tokens=7
    )
    for forged_cap in (None, 8, 131_072):
        forged = {**req, "max_tokens": forged_cap}
        with pytest.raises(mp.MeshRequestError):
            mp.verify_request(
                json.dumps(forged).encode(), node_id="n", token="tok", nonce_cache=mp.NonceCache()
            )
    verified = mp.verify_request(
        json.dumps(req).encode(), node_id="n", token="tok", nonce_cache=mp.NonceCache()
    )
    assert verified.max_tokens == 7


def test_no_cap_and_every_cap_have_different_digests() -> None:
    assert len({mp._body_digest("m", "p", False, cap) for cap in (None, 1, 7, 1024)}) == 4


@pytest.mark.parametrize("bad", [0, -1, 131_073, True, 7.0, "7"])
def test_a_malformed_cap_is_refused(bad: object) -> None:
    with pytest.raises(ValueError):
        cap: Any = bad  # deliberately the wrong type
        mp.build_request(
            node_id="n", model="m", prompt="p", stream=False, token="t", max_tokens=cap
        )
    req = mp.build_request(node_id="n", model="m", prompt="p", stream=False, token="t")
    with pytest.raises(mp.MeshRequestError) as raised:
        mp.verify_request(
            json.dumps({**req, "max_tokens": bad}).encode(),
            node_id="n",
            token="t",
            nonce_cache=mp.NonceCache(),
        )
    assert raised.value.status == 400


def test_temperature_is_signed() -> None:
    """PROTOCOL_VERSION 4: a mesh peer cannot strip, add or change the temperature."""
    req = mp.build_request(
        node_id="n", model="m", prompt="p", stream=False, token="tok", temperature=0.25
    )
    for forged in (None, 0.0, 0.26, 2):
        with pytest.raises(mp.MeshRequestError):
            mp.verify_request(
                json.dumps({**req, "temperature": forged}).encode(),
                node_id="n",
                token="tok",
                nonce_cache=mp.NonceCache(),
            )
    unset = mp.build_request(node_id="n", model="m", prompt="p", stream=False, token="tok")
    with pytest.raises(mp.MeshRequestError):
        mp.verify_request(
            json.dumps({**unset, "temperature": 0.0}).encode(),
            node_id="n",
            token="tok",
            nonce_cache=mp.NonceCache(),
        )
    verified = mp.verify_request(
        json.dumps(req).encode(), node_id="n", token="tok", nonce_cache=mp.NonceCache()
    )
    assert verified.temperature == 0.25


def test_a_json_integer_temperature_signs_like_its_float() -> None:
    """A peer serialising 1 where Python wrote 1.0 still verifies: both digest a float."""
    req = mp.build_request(
        node_id="n", model="m", prompt="p", stream=False, token="tok", temperature=1
    )
    wire = json.dumps({**req, "temperature": 1}).encode()
    assert mp.verify_request(wire, node_id="n", token="tok").temperature == 1.0


def test_no_temperature_and_every_temperature_have_different_digests() -> None:
    temps = (None, 0.0, 0.5, 1.0, 2.0)
    assert len({mp._body_digest("m", "p", False, None, t) for t in temps}) == len(temps)


@pytest.mark.parametrize("bad", [-0.01, 2.01, math.nan, math.inf, True, "0.5"])
def test_a_malformed_temperature_is_refused(bad: object) -> None:
    with pytest.raises(ValueError):
        temperature: Any = bad  # deliberately the wrong type
        mp.build_request(
            node_id="n", model="m", prompt="p", stream=False, token="t", temperature=temperature
        )
    req = mp.build_request(node_id="n", model="m", prompt="p", stream=False, token="t")
    with pytest.raises(mp.MeshRequestError) as raised:
        mp.verify_request(
            json.dumps({**req, "temperature": bad}).encode(),
            node_id="n",
            token="t",
            nonce_cache=mp.NonceCache(),
        )
    assert raised.value.status == 400
