"""Every mesh decode boundary is TOTAL: validated data out, or its one documented error.

The independent verifier failed decision D13 twice for the same reason: a decoder
caught some exception types and not others, and each one that escaped changed what
the system did with a hostile payload -- a node that sent no reply at all, or a
Scheduler drain that read "unavailable" and fell back to HTTP. Patching one type at a
time lost twice, so this file asserts the contract itself: whatever bytes arrive,
`verify_request` raises only `MeshRequestError`, `verify_reply` only `MeshReplyError`,
and `open_envelope` only `MeshAuthError`.

Two layers. The explicit cases are the ones the verifier found by hand
(`timestamp: 10**400` is an OverflowError in `float()`; a lone surrogate is a
UnicodeEncodeError when a field is encoded for the HMAC). The fuzz loop is a seeded
generator -- `hypothesis` is not a dev dependency -- so a failure reproduces exactly.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib
import json
import math
import random
from collections.abc import Callable
from typing import Any

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pi_shared.mesh_auth import (
    ENVELOPE_VERSION,
    PURPOSE_HEARTBEAT,
    MeshAuthError,
    _associated_data,
    derive_key,
    open_envelope,
    seal,
)
from pi_shared.mesh_protocol import (
    MeshReplyError,
    MeshRequestError,
    build_request,
    encode_chunk,
    encode_result,
    verify_reply,
    verify_request,
)

NODE_ID = "node-total"
TOKEN = "total-token"
NONCE = "a" * 32
NOW = 1_800_000_000.0
SEED = 20261110
CASES = 3000

SURROGATE = "\ud800"


def _request_with(signed_nonce: str = NONCE, **overrides: Any) -> bytes:
    """A validly signed, fresh request with some fields replaced after signing.

    `json.dumps` escapes a lone surrogate as `\\ud800`, so the bytes are valid ASCII
    and `json.loads` hands the surrogate back -- exactly what a hostile sender does.
    The nonce is passed in: left to `build_request`, it is `secrets.token_hex`, and the
    nonce and the signature over it would differ on every run.
    """
    envelope = build_request(
        node_id=NODE_ID,
        model="m",
        prompt="p",
        stream=False,
        token=TOKEN,
        timestamp=NOW,
        nonce=signed_nonce,
    )
    envelope.update(overrides)
    return json.dumps(envelope).encode("ascii")


def _reply_with(**overrides: Any) -> bytes:
    body = json.loads(encode_result("m", "r", node_id=NODE_ID, nonce=NONCE, token=TOKEN))
    body.update(overrides)
    return json.dumps(body).encode("ascii")


# --- The verifier's cases, by name -------------------------------------------------

# A malformed field is a 400. A signature that is no valid token is a wrong signature,
# 401, as `packages/node/tests/test_mesh_protocol.py` pins for non-ASCII ones.
_VERIFIER_REQUESTS = [
    pytest.param({"timestamp": 10**400}, 400, id="timestamp-10**400"),
    pytest.param({"timestamp": -(10**400)}, 400, id="timestamp-minus-10**400"),
    pytest.param({"signature": SURROGATE}, 401, id="surrogate-signature"),
    pytest.param({"nonce": SURROGATE}, 400, id="surrogate-nonce"),
    pytest.param({"model": SURROGATE}, 400, id="surrogate-model"),
    pytest.param({"prompt": SURROGATE}, 400, id="surrogate-prompt"),
]


@pytest.mark.parametrize(("overrides", "status"), _VERIFIER_REQUESTS)
def test_the_verifiers_requests_are_refused(overrides: dict[str, Any], status: int) -> None:
    with pytest.raises(MeshRequestError) as excinfo:
        verify_request(_request_with(**overrides), node_id=NODE_ID, token=TOKEN, now=NOW)
    assert excinfo.value.status == status


@pytest.mark.parametrize("timestamp", [math.inf, -math.inf, 1e300])
def test_a_non_finite_or_absurd_timestamp_is_a_400(timestamp: float) -> None:
    """`json.dumps` writes these as `Infinity` / `1e+300`, which `json.loads` accepts."""
    with pytest.raises(MeshRequestError) as excinfo:
        verify_request(_request_with(timestamp=timestamp), node_id=NODE_ID, token=TOKEN, now=NOW)
    assert excinfo.value.status == 400


def test_a_nan_timestamp_does_not_pass_the_freshness_window() -> None:
    """`abs(now - nan) > 30` is False, so NaN used to pass the freshness check."""
    with pytest.raises(MeshRequestError, match="Malformed"):
        verify_request(_request_with(timestamp=math.nan), node_id=NODE_ID, token=TOKEN, now=NOW)


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"nonce": SURROGATE}, id="surrogate-nonce"),
        pytest.param({"sig": SURROGATE}, id="surrogate-sig"),
        pytest.param({"nonce": "é" * 32}, id="non-ascii-nonce"),
        pytest.param({"sig": "é" * 64}, id="non-ascii-sig"),
    ],
)
def test_the_verifiers_replies_are_a_mesh_reply_error(overrides: dict[str, Any]) -> None:
    with pytest.raises(MeshReplyError):
        verify_reply(_reply_with(**overrides), node_id=NODE_ID, nonce=NONCE, token=TOKEN)


def test_the_baselines_are_accepted() -> None:
    """The fuzz below is meaningless if the unmutated documents are refused too."""
    assert verify_request(_request_with(), node_id=NODE_ID, token=TOKEN, now=NOW).prompt == "p"
    assert verify_reply(_reply_with(), node_id=NODE_ID, nonce=NONCE, token=TOKEN)["response"]
    sealed = seal({"x": 1}, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT)
    assert open_envelope(sealed, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT)


# --- The fuzz ----------------------------------------------------------------------


def _hostile_scalar(rng: random.Random) -> Any:
    return rng.choice(
        [
            None,
            True,
            False,
            0,
            -1,
            1,
            10**400,
            -(10**400),
            2**63,
            1e308,
            -1e308,
            math.nan,
            math.inf,
            -math.inf,
            0.5,
            "",
            SURROGATE,
            "\udfff",
            "a" + SURROGATE + "b",
            "\x00",
            "\n",
            "é",
            "\U0001f600",
            "a" * rng.randint(0, 300),
            NONCE,
            NODE_ID,
            "1",
        ]
    )


def _hostile_value(rng: random.Random, depth: int = 0) -> Any:
    roll = rng.random()
    if depth > 3 or roll < 0.6:
        return _hostile_scalar(rng)
    if roll < 0.8:
        return [_hostile_value(rng, depth + 1) for _ in range(rng.randint(0, 3))]
    return {
        str(_hostile_scalar(rng)): _hostile_value(rng, depth + 1) for _ in range(rng.randint(0, 3))
    }


def _serialise(rng: random.Random, document: Any) -> bytes | str:
    """Render a document the several ways a sender could, then maybe corrupt it."""
    style = rng.randint(0, 4)
    if style == 0:
        return json.dumps(document)  # str, surrogates escaped
    if style == 1:
        text = json.dumps(document, ensure_ascii=False)
        return text.encode("utf-8", "surrogatepass")  # raw surrogate bytes: invalid UTF-8
    if style == 2:
        raw = bytearray(json.dumps(document).encode("ascii"))
        for _ in range(rng.randint(1, 4)):
            if raw:
                raw[rng.randrange(len(raw))] = rng.randrange(256)  # invalid UTF-8, broken JSON
        return bytes(raw)
    if style == 3:
        depth = rng.choice([10, 1000, 100_000])
        opener, closer = rng.choice([("[", "]"), ('{"a":', "}")])
        return (opener * depth + "1" + closer * depth).encode("ascii")
    return bytes(rng.randrange(256) for _ in range(rng.randint(0, 64)))


_REQUEST_FIELDS = ("v", "node_id", "model", "prompt", "stream", "nonce", "timestamp", "signature")
_REPLY_FIELDS = ("ok", "model", "response", "nonce", "sig", "i", "chunk", "done", "status")


def _mutated(rng: random.Random, base: dict[str, Any], fields: tuple[str, ...]) -> Any:
    """A near-valid document: most fields right, a few hostile, sometimes not a dict."""
    if rng.random() < 0.1:
        return _hostile_value(rng)
    document = dict(base)
    for _ in range(rng.randint(1, 3)):
        field = rng.choice(fields)
        if rng.random() < 0.15:
            document.pop(field, None)
        else:
            document[field] = _hostile_value(rng)
    return document


def _run(
    cases: list[bytes | str], decode: Callable[[bytes | str], Any], allowed: type[Exception]
) -> None:
    escaped: dict[str, str] = {}
    for raw in cases:
        try:
            decode(raw)
        except allowed:
            pass
        except Exception as exc:
            escaped.setdefault(type(exc).__name__, repr(raw)[:120])
    assert not escaped, f"exceptions escaped the {allowed.__name__} contract: {escaped}"


def _request_cases() -> list[bytes | str]:
    rng = random.Random(SEED)
    base = json.loads(_request_with(signed_nonce=rng.randbytes(16).hex()))
    return [_serialise(rng, _mutated(rng, base, _REQUEST_FIELDS)) for _ in range(CASES)]


def test_fuzzed_requests_raise_only_mesh_request_error() -> None:
    _run(
        _request_cases(),
        lambda raw: verify_request(raw, node_id=NODE_ID, token=TOKEN, now=NOW),
        MeshRequestError,
    )


def _reply_cases() -> list[bytes | str]:
    rng = random.Random(SEED + 1)
    bases = [
        json.loads(_reply_with()),
        json.loads(encode_chunk(0, "c", node_id=NODE_ID, nonce=NONCE, token=TOKEN)),
    ]
    return [_serialise(rng, _mutated(rng, rng.choice(bases), _REPLY_FIELDS)) for _ in range(CASES)]


def test_fuzzed_replies_raise_only_mesh_reply_error() -> None:
    _run(
        _reply_cases(),
        lambda raw: verify_reply(raw, node_id=NODE_ID, nonce=NONCE, token=TOKEN),
        MeshReplyError,
    )


def _envelope_around(plaintext: bytes, rng: random.Random) -> str:
    """What `seal` builds, but with the IV drawn from the seeded RNG, not `os.urandom`."""
    iv = rng.randbytes(12)
    ciphertext = AESGCM(derive_key(TOKEN, PURPOSE_HEARTBEAT)).encrypt(
        iv, plaintext, _associated_data(NODE_ID, PURPOSE_HEARTBEAT)
    )
    return json.dumps(
        {
            "v": ENVELOPE_VERSION,
            "node_id": NODE_ID,
            "iv": base64.b64encode(iv).decode("ascii"),
            "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        }
    )


def _envelope_cases() -> list[bytes | str]:
    rng = random.Random(SEED + 2)
    # Not `seal(...)`: its IV is `os.urandom`. `test_a_seeded_envelope_opens_like_a_sealed_one`
    # pins that this base is a valid envelope, so the mutations start from a real one.
    base = json.loads(_envelope_around(json.dumps({"x": 1}).encode("utf-8"), rng))
    cases: list[bytes | str] = []
    for _ in range(CASES):
        if rng.random() < 0.3:
            # Authenticated outer layer, hostile plaintext: the inner decode's turn.
            inner = _serialise(rng, _hostile_value(rng))
            plaintext = inner if isinstance(inner, bytes) else inner.encode()
            cases.append(_envelope_around(plaintext, rng))
        else:
            fields = ("v", "node_id", "iv", "ciphertext")
            cases.append(_serialise(rng, _mutated(rng, base, fields)))
    return cases


def test_fuzzed_envelopes_raise_only_mesh_auth_error() -> None:
    _run(
        _envelope_cases(),
        lambda raw: open_envelope(raw, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT),  # type: ignore[arg-type]
        MeshAuthError,
    )


def test_a_seeded_envelope_opens_like_a_sealed_one() -> None:
    sealed = seal({"x": 1}, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT)
    seeded = _envelope_around(json.dumps({"x": 1}).encode("utf-8"), random.Random(SEED))
    assert json.loads(seeded).keys() == json.loads(sealed).keys()
    opened = open_envelope(seeded, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT)
    assert opened == {"x": 1}


def _digest(cases: list[bytes | str]) -> str:
    """One hash over the case list; the type is in it, so `b"x"` and `"x"` differ."""
    hasher = hashlib.sha256()
    for raw in cases:
        data = raw if isinstance(raw, bytes) else raw.encode("utf-8", "surrogatepass")
        hasher.update(b"b" if isinstance(raw, bytes) else b"s")
        hasher.update(len(data).to_bytes(8, "big"))
        hasher.update(data)
    return hasher.hexdigest()


@pytest.mark.parametrize(
    "generate",
    [
        pytest.param(_request_cases, id="requests"),
        pytest.param(_reply_cases, id="replies"),
        pytest.param(_envelope_cases, id="envelopes"),
    ],
)
def test_the_fuzz_cases_are_identical_on_every_run(
    generate: Callable[[], list[bytes | str]],
) -> None:
    """The docstring promises a failure reproduces exactly; this is what holds it to that.

    A random nonce (and so signature) or IV anywhere in a base document makes every
    generated case differ between runs, and a failing case cannot be replayed.
    """
    assert _digest(generate()) == _digest(generate())


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(None, id="none"),
        pytest.param(12, id="int"),
        pytest.param(bytearray(b"{}"), id="bytearray"),
    ],
)
def test_a_payload_of_the_wrong_type_is_still_the_documented_error(raw: Any) -> None:
    with pytest.raises(MeshRequestError):
        verify_request(raw, node_id=NODE_ID, token=TOKEN, now=NOW)
    with pytest.raises(MeshReplyError):
        verify_reply(raw, node_id=NODE_ID, nonce=NONCE, token=TOKEN)
    with pytest.raises(MeshAuthError):
        open_envelope(raw, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT)


_BASE_EXCEPTIONS = [
    pytest.param(asyncio.CancelledError, id="CancelledError"),
    pytest.param(KeyboardInterrupt, id="KeyboardInterrupt"),
    pytest.param(SystemExit, id="SystemExit"),
    pytest.param(GeneratorExit, id="GeneratorExit"),
]


def _decode_request() -> Any:
    return verify_request(_request_with(), node_id=NODE_ID, token=TOKEN, now=NOW)


def _decode_reply() -> Any:
    return verify_reply(_reply_with(), node_id=NODE_ID, nonce=NONCE, token=TOKEN)


def _decode_envelope() -> Any:
    sealed = seal({"x": 1}, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT)
    return open_envelope(sealed, node_id=NODE_ID, token=TOKEN, purpose=PURPOSE_HEARTBEAT)


# Each decoder's public function wraps a private one in the catch-all. The patched
# name is called INSIDE that try, so a catch-all widened to BaseException would eat it.
_DECODERS = [
    pytest.param("pi_shared.mesh_protocol", "_decode_json", _decode_request, id="verify_request"),
    pytest.param("pi_shared.mesh_protocol", "_decode_json", _decode_reply, id="verify_reply"),
    pytest.param("pi_shared.mesh_auth", "_open_envelope", _decode_envelope, id="open_envelope"),
]


@pytest.mark.parametrize("error", _BASE_EXCEPTIONS)
@pytest.mark.parametrize(("module", "inner", "decode"), _DECODERS)
def test_base_exceptions_are_not_swallowed(
    monkeypatch: pytest.MonkeyPatch,
    module: str,
    inner: str,
    decode: Callable[[], Any],
    error: type[BaseException],
) -> None:
    """Total over Exception, never over BaseException: a Ctrl-C or a task cancellation
    must still stop us, not come back as a refused payload."""

    def interrupt(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(importlib.import_module(module), inner, interrupt)
    with pytest.raises(error):
        decode()
