"""Every mesh decode raises its module's ONE error type, whatever json.loads raises.

json.loads raises more than JSONDecodeError on hostile input. A 4301-digit integer is
a plain ValueError (the int/str conversion limit) and nesting past the stack is a
RecursionError. The reply decoder caught only JSONDecodeError, so both escaped
verify_reply into the Scheduler's drain catch-all, became MeshUnavailableError and fell
back to HTTP -- the downgrade decision D13 forbids. The same narrow catch sat on the
node's request decoder (an escaped error there sent no reply at all) and on the
envelope's decrypted payload. M-eabf29d96f fixed the envelope's outer decode only.
"""

from __future__ import annotations

import base64
import json
import os

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pi_shared.mesh_auth import (
    ENVELOPE_VERSION,
    PURPOSE_HEARTBEAT,
    MeshAuthError,
    _associated_data,
    derive_key,
    open_envelope,
)
from pi_shared.mesh_protocol import (
    MAX_PAYLOAD_BYTES,
    MeshReplyError,
    MeshRequestError,
    encode_request,
    encode_result,
    verify_reply,
    verify_request,
)

NODE_ID = "node-malformed"
TOKEN = "malformed-token"
NONCE = "n-1"
_DEPTH = 1_000_000

_HOSTILE = [
    pytest.param(b'{"ok": true, "x": ' + b"1" * 4301 + b"}", id="4301-digit-int"),
    pytest.param(b'{"ok": true, "x": ' + b"[" * _DEPTH + b"]" * _DEPTH + b"}", id="deep"),
]


@pytest.mark.parametrize("raw", _HOSTILE)
def test_a_hostile_reply_is_a_mesh_reply_error(raw: bytes) -> None:
    with pytest.raises(MeshReplyError):
        verify_reply(raw, node_id=NODE_ID, nonce=NONCE, token=TOKEN)


@pytest.mark.parametrize("raw", _HOSTILE)
def test_a_hostile_request_is_a_400(raw: bytes) -> None:
    with pytest.raises(MeshRequestError) as excinfo:
        verify_request(raw, node_id=NODE_ID, token=TOKEN)
    assert excinfo.value.status == 400


def test_a_validly_signed_reply_over_the_size_bound_is_refused() -> None:
    """The bound is checked before parsing, so a signature cannot buy past it."""
    raw = encode_result("m", "a" * MAX_PAYLOAD_BYTES, node_id=NODE_ID, nonce=NONCE, token=TOKEN)
    with pytest.raises(MeshReplyError, match="too large"):
        verify_reply(raw, node_id=NODE_ID, nonce=NONCE, token=TOKEN)


def test_a_reply_under_the_size_bound_is_accepted() -> None:
    raw = encode_result("m", "a" * 1024, node_id=NODE_ID, nonce=NONCE, token=TOKEN)
    assert verify_reply(raw, node_id=NODE_ID, nonce=NONCE, token=TOKEN)["response"] == "a" * 1024


def test_a_validly_signed_request_over_the_size_bound_is_refused() -> None:
    raw = encode_request(
        node_id=NODE_ID, model="m", prompt="a" * MAX_PAYLOAD_BYTES, stream=False, token=TOKEN
    )
    with pytest.raises(MeshRequestError, match="too large") as excinfo:
        verify_request(raw, node_id=NODE_ID, token=TOKEN)
    assert excinfo.value.status == 400


def _sealed_plaintext(plaintext: bytes) -> str:
    """An envelope that authenticates, around a plaintext `seal` would never produce."""
    iv = os.urandom(12)
    ciphertext = AESGCM(derive_key(TOKEN, PURPOSE_HEARTBEAT)).encrypt(
        iv, plaintext, _associated_data(NODE_ID, PURPOSE_HEARTBEAT)
    )
    return json.dumps(
        {
            "v": ENVELOPE_VERSION,
            "node_id": NODE_ID,
            "iv": base64.b64encode(iv).decode("utf-8"),
            "ciphertext": base64.b64encode(ciphertext).decode("utf-8"),
        }
    )


@pytest.mark.parametrize(
    "plaintext",
    [
        pytest.param(b'{"x": ' + b"1" * 4301 + b"}", id="4301-digit-int"),
        pytest.param(b"[" * _DEPTH + b"]" * _DEPTH, id="deep"),
        pytest.param(b'{"x": "\xff"}', id="not-utf8"),
    ],
)
def test_a_hostile_decrypted_payload_is_a_mesh_auth_error(plaintext: bytes) -> None:
    with pytest.raises(MeshAuthError):
        open_envelope(
            _sealed_plaintext(plaintext), node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT
        )
