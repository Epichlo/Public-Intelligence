"""Wire contract for inference dispatched over the Zenoh mesh.

The Scheduler cannot dial a node behind residential NAT: `install.sh` leaves every node
registering `ip_address = 127.0.0.1`, and a home router has no inbound port to forward.
The node does already open an outbound Zenoh session and hold it open, for heartbeats,
liveliness, and telemetry. Inference rides that same session -- the node declares a
queryable, the Scheduler queries it, and replies travel back down the connection the node
itself established. See `specs/node-reachability.md`.

This module is the envelope both sides must agree on, and it is duplicated
BYTE-IDENTICALLY at:

    Node/src/node/core/mesh_protocol.py
    Scheduler/src/scheduler/core/mesh_protocol.py

joining the modules CLAUDE.md warns about (`quantization.py`, `local_boundary.py`,
`kv_cache.py`, `transport.py`). There is no shared installable package to hold it --
`src/shared/` is an unimported third copy of the artifact store, not a dependency of
either service. Unlike those four, this pair is guarded: `tests/test_mesh_protocol_parity.py`
in the root suite -- the only interpreter where both packages import -- fails if the two
files diverge or stop interoperating. Change one, change the other.

## Authentication

The HTTP `/infer` path sends the node's actual credential in `X-Network-Auth-Token`.
Putting that in a mesh payload would expose it to the router operator and to anyone who
can read the link, since Zenoh links are plaintext TCP under the default config. So a mesh
request carries a proof of possession instead: an HMAC over the request, keyed by the
token. The token never crosses the wire, and because the signature covers a digest of the
body, a captured request cannot be edited into a different prompt.

Verification fails CLOSED, matching `node/api/auth.py`: a node with no token configured
serves nothing over the mesh either.

Replay is bounded two ways -- a +/-30s freshness window (the same one
`zenoh_router._process_telemetry` applies to telemetry) and single-use nonces. Telemetry
does not do the nonce half, so a captured telemetry envelope stays replayable inside its
window; that is a pre-existing gap in a different envelope, not something fixed here.

What is deliberately NOT protected: the prompt and the completion cross the router in
plaintext, exactly as they do today over `http://`. The HMAC keeps the credential off the
wire; it does not make the mesh confidential. TLS on Zenoh links is its own piece of work.

## Replies are signed too (decision D13)

Every reply a node sends for a request it has verified -- result, stream chunk,
terminator, error -- carries the request's nonce and an HMAC keyed by the same node
token, over the canonical JSON of the whole reply. The Scheduler verifies each one
against the nonce it generated, so a reply cannot be forged by another mesh peer, nor
replayed from or swapped into a different request. An unsigned or invalid reply is a
node failure (502), never data. The one unsigned reply is the refusal of a request
that did not verify (`encode_unsigned_error`): the node signs only after verifying, so
it is not a signing oracle for whatever nonce a stranger sends it.
"""

from __future__ import annotations

# Explicit, because the per-service re-export shims in `node.core` and
# `scheduler.core` star-import from here. A `*` without `__all__` would export
# this module's own imports into both services' namespaces.
__all__ = [
    "INFER_KEY_TEMPLATE",
    "MAX_CLOCK_SKEW_SECONDS",
    "MAX_PAYLOAD_BYTES",
    "MAX_TEMPERATURE",
    "MAX_TOKENS_LIMIT",
    "NODE_ID_PATTERN",
    "NONCE_CACHE_SIZE",
    "PROTOCOL_VERSION",
    "MeshInferenceRequest",
    "MeshReplyError",
    "MeshRequestError",
    "NonceCache",
    "build_request",
    "encode_chunk",
    "encode_done",
    "encode_error",
    "encode_request",
    "encode_result",
    "encode_unsigned_error",
    "infer_key_expr",
    "verify_reply",
    "verify_request",
]

import hashlib
import hmac
import json
import math
import re
import secrets
import struct
import threading
import time
from dataclasses import dataclass
from typing import Any, TypeGuard

# Key expression a node serves inference on. `{node_id}` is a concrete segment, so one
# node's queryable never matches another's query.
INFER_KEY_TEMPLATE = "public-intelligence/net/{node_id}/infer"

# Requests older or newer than this are refused. Matches the telemetry window in
# `zenoh_router._process_telemetry` so there is one staleness rule to reason about.
MAX_CLOCK_SKEW_SECONDS = 30.0

# Nonces retained for single-use enforcement. 4096 covers one skew window at about
# 68 req/s. Beyond that, NonceCache.claim refuses new requests (503) rather than evict
# a nonce that could still be replayed.
NONCE_CACHE_SIZE = 4096

# 2: length-prefixed body digest (M-2b51a5239e).
# 3: the digest also binds `max_tokens`, so the generation cap the gateway was asked
#    for cannot be stripped or raised by a mesh peer on the way to the node.
# 4: the digest also binds `temperature` (M-cfea309e1b), for the same reason.
PROTOCOL_VERSION = 4

# The largest `max_tokens` either side accepts; the gateway's own bound.
MAX_TOKENS_LIMIT = 131_072

# The largest `temperature` either side accepts: OpenAI's range is 0..2.
MAX_TEMPERATURE = 2.0

# Largest request or reply either side will parse. Checked BEFORE json.loads, because
# parsing is work done for an unauthenticated sender: the signature can only be
# checked once the document is decoded. Far above any real prompt or completion.
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024


class MeshRequestError(Exception):
    """A mesh inference request failed verification and must not be served.

    Attributes:
        status: HTTP-equivalent status to report back to the caller, so the mesh path
            and the HTTP path describe the same failure the same way.
    """

    def __init__(self, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.status = status


class MeshReplyError(Exception):
    """A mesh reply is unsigned, signed for another request, or forged.

    The Scheduler treats this as a node failure, never as data (decision D13).
    """


@dataclass(frozen=True)
class MeshInferenceRequest:
    """A verified inference request received over the mesh.

    `nonce` is the request's own, which every reply is signed over (D13).
    """

    node_id: str
    model: str
    prompt: str
    stream: bool
    nonce: str
    max_tokens: int | None = None
    temperature: float | None = None


# A node id is spliced into Zenoh key expressions, where '*', '**' and '/' are
# wildcards and separators: an id of "*" put a wildcard into another node's topic
# (audit finding M-5ac473d974). One definition, used by the Scheduler's models too.
# Always apply it with `fullmatch`: under `re.match`, `$` also matches before a final
# newline, so "node\n" passed. Pydantic's Rust regex has no such quirk.
NODE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"
_NODE_ID = re.compile(NODE_ID_PATTERN)


def infer_key_expr(node_id: str) -> str:
    """Return the Zenoh key expression a given node serves inference on."""
    if not _NODE_ID.fullmatch(node_id):
        msg = f"node id {node_id!r} is not a plain name; refusing to build a key expression"
        raise ValueError(msg)
    return INFER_KEY_TEMPLATE.format(node_id=node_id)


def _canonical_timestamp(timestamp: float) -> str:
    """Render a timestamp the one way both signer and verifier must agree on.

    Signing the raw float would make the signature depend on float repr surviving a
    JSON round-trip. Fixed precision removes that dependency.
    """
    return f"{timestamp:.6f}"


def _body_digest(
    model: str,
    prompt: str,
    stream: bool,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> str:
    """Digest the parts of the request the signature must bind to.

    Each field is its UTF-8 bytes behind an 8-byte big-endian length, so no
    combination of model and prompt can be re-split into a different request with the
    same digest. The NUL separators this replaced assumed NUL could not occur in a
    field, and JSON's `\u0000` puts one there (M-2b51a5239e; PROTOCOL_VERSION 2).
    `stream` is rendered as 1/0 rather than Python's `True`/`False` to keep the contract
    language-independent. `max_tokens` (PROTOCOL_VERSION 3) is 8 big-endian bytes, 0 for
    none -- 0 is never a valid cap, so "no cap" and every cap have distinct digests.
    `temperature` (PROTOCOL_VERSION 4) is one presence byte, then, when present, its
    IEEE-754 binary64 big-endian value: 0 is a valid temperature, so absence needs its
    own byte. It is digested as a float, so a JSON `1` and `1.0` sign alike.
    """
    digest = hashlib.sha256()
    for field in (model, prompt):
        raw = field.encode("utf-8")
        digest.update(len(raw).to_bytes(8, "big") + raw)
    digest.update(b"1" if stream else b"0")
    digest.update((max_tokens or 0).to_bytes(8, "big"))
    if temperature is None:
        digest.update(b"\x00")
    else:
        digest.update(b"\x01" + struct.pack(">d", float(temperature)))
    return digest.hexdigest()


def _signature(
    token: str,
    node_id: str,
    nonce: str,
    timestamp: float,
    body_digest: str,
) -> str:
    """Compute the proof of possession for one request."""
    message = f"{node_id}\n{nonce}\n{_canonical_timestamp(timestamp)}\n{body_digest}"
    return hmac.new(
        token.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


class NonceCache:
    """Bounded single-use nonce store.

    Thread-safe because Zenoh dispatches queryable callbacks from its own thread pool,
    and verification runs on that thread rather than the event loop.
    """

    def __init__(self, capacity: int = NONCE_CACHE_SIZE) -> None:
        self._capacity = capacity
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def claim(self, nonce: str, timestamp: float) -> bool:
        """Record a nonce, returning False if it has already been used.

        Args:
            nonce: The nonce to claim.
            timestamp: Request timestamp, retained so the oldest entry is the one
                evicted when the cache is full.

        Returns:
            True if this is the first time the nonce has been seen.

        Raises:
            MeshRequestError: 503 when the cache is full of nonces still inside the
                replay window. The set lives in memory only, so a restart forgets
                it; a request captured in the last MAX_CLOCK_SKEW_SECONDS before a
                restart can be replayed once after it. That is accepted.
        """
        with self._lock:
            if nonce in self._seen:
                return False
            if len(self._seen) >= self._capacity:
                # Only a nonce whose request verify_request would now refuse as stale
                # may be forgotten. Evicting the oldest regardless made a captured
                # request replayable inside its window once traffic filled the cache
                # (M-fb3982bb4d, M-ca56fe7e41).
                horizon = time.time() - MAX_CLOCK_SKEW_SECONDS
                for key in [k for k, ts in self._seen.items() if ts < horizon]:
                    del self._seen[key]
            if len(self._seen) >= self._capacity:
                # Full of live nonces: refuse rather than forget one. Fail closed.
                raise MeshRequestError(
                    "Too many mesh requests inside the replay window to verify this one "
                    "is fresh; retry shortly.",
                    status=503,
                )
            self._seen[nonce] = timestamp
            return True


def _decode_json(payload: bytes | str) -> Any:
    """Parse one mesh payload. May raise anything; the public decoders wrap it."""
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8")
    return json.loads(payload)


# A timestamp outside this range is malformed, not merely stale: it is checked before
# any arithmetic, so `10**400` cannot reach `float()` (OverflowError) and NaN -- for
# which `abs(now - nan) > window` is False -- cannot pass the freshness window.
_MAX_TIMESTAMP = 2.0**40

# A nonce or signature is a printable ASCII token, never free text: what the signer
# produces is hex. Checking the shape up front means no attacker-chosen character
# reaches `.encode()` or `compare_digest`.
_TOKEN = re.compile(r"[\x21-\x7e]{1,256}")


def _is_timestamp(value: object) -> TypeGuard[int | float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return 0 <= value <= _MAX_TIMESTAMP


def _is_max_tokens(value: object) -> TypeGuard[int | None]:
    """None, or a plain int (not a bool) within the gateway's bound."""
    return value is None or (
        isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_TOKENS_LIMIT
    )


def _is_temperature(value: object) -> TypeGuard[int | float | None]:
    """None, or a finite int or float (not a bool) within OpenAI's 0..2."""
    if value is None:
        return True
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and 0 <= value <= MAX_TEMPERATURE


def _is_token(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and _TOKEN.fullmatch(value) is not None


def _is_text(value: object) -> TypeGuard[str]:
    """A str that survives UTF-8 encoding, i.e. one holding no lone surrogate."""
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def build_request(
    *,
    node_id: str,
    model: str,
    prompt: str,
    stream: bool,
    token: str,
    max_tokens: int | None = None,
    temperature: float | None = None,
    timestamp: float | None = None,
    nonce: str | None = None,
) -> dict[str, Any]:
    """Build a signed mesh inference request.

    Args:
        node_id: Node the request is addressed to. Bound into the signature so a request
            captured from one node cannot be replayed against another.
        model: Model name to run.
        prompt: Prompt text.
        stream: Whether the node should reply with a chunk sequence.
        token: The target node's auth token. Used as the HMAC key only; never sent.
        max_tokens: The most tokens the node may generate, or None for its default.
            Signed, so it cannot be edited in transit.
        temperature: Sampling temperature in 0..2, or None for the node's default.
            Signed, like `max_tokens`.
        timestamp: Override for the request time. Tests use it to forge staleness.
        nonce: Override for the nonce. Tests use it to forge a replay.

    Returns:
        The envelope, ready to serialise.
    """
    ts = time.time() if timestamp is None else timestamp
    nonce_value = secrets.token_hex(16) if nonce is None else nonce
    if not _is_max_tokens(max_tokens):
        msg = f"max_tokens must be None or an int in 1..{MAX_TOKENS_LIMIT}"
        raise ValueError(msg)
    if not _is_temperature(temperature):
        msg = f"temperature must be None or a finite number in 0..{MAX_TEMPERATURE}"
        raise ValueError(msg)
    temperature = None if temperature is None else float(temperature)
    digest = _body_digest(model, prompt, stream, max_tokens, temperature)
    return {
        "v": PROTOCOL_VERSION,
        "node_id": node_id,
        "model": model,
        "prompt": prompt,
        "stream": stream,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "nonce": nonce_value,
        "timestamp": ts,
        "signature": _signature(token, node_id, nonce_value, ts, digest),
    }


def encode_request(**kwargs: Any) -> bytes:
    """Build and serialise a signed request. See `build_request` for arguments."""
    return json.dumps(build_request(**kwargs)).encode("utf-8")


def verify_request(
    payload: bytes | str,
    *,
    node_id: str,
    token: str | None,
    nonce_cache: NonceCache | None = None,
    now: float | None = None,
) -> MeshInferenceRequest:
    """Verify an incoming mesh request and return it, or refuse to serve it.

    Args:
        payload: Raw query payload.
        node_id: The verifying node's own id. A request addressed elsewhere is refused.
        token: The verifying node's auth token. `None` or empty fails closed.
        nonce_cache: Single-use nonce store. Omitted only where replay is not a concern
            (a caller verifying its own freshly built request, i.e. tests).
        now: Override for the current time.

    Returns:
        The verified request.

    Raises:
        MeshRequestError: On any verification failure. The message is safe to return
            to the caller; it never distinguishes a wrong signature from an unknown
            token, so it cannot be used to probe for valid credentials. Nothing else
            escapes: the contract is total over `Exception` (decision D13), because an
            escaped error sends the Scheduler no reply, which it reads as silence.
    """
    try:
        return _verify_request(
            payload, node_id=node_id, token=token, nonce_cache=nonce_cache, now=now
        )
    except MeshRequestError:
        raise
    except Exception as exc:
        # Total, not a list of types: patching one exception type at a time lost
        # twice (OverflowError, UnicodeEncodeError). BaseException still propagates.
        raise MeshRequestError("Malformed mesh request payload.", status=400) from exc


def _verify_request(
    payload: bytes | str,
    *,
    node_id: str,
    token: str | None,
    nonce_cache: NonceCache | None,
    now: float | None,
) -> MeshInferenceRequest:
    if not token:
        # Fail closed, as `verify_node_auth` does: an unconfigured node serves nothing.
        raise MeshRequestError(
            "Node is not configured for network auth. Set NODE_NETWORK_AUTH_TOKEN in "
            "Node/.env (the installer generates one) and restart the node.",
            status=401,
        )

    if len(payload) > MAX_PAYLOAD_BYTES:
        raise MeshRequestError("Mesh request payload is too large.", status=400)
    envelope = _decode_json(payload)

    if not isinstance(envelope, dict):
        raise MeshRequestError("Malformed mesh request payload.", status=400)

    version = envelope.get("v")
    if version != PROTOCOL_VERSION:
        raise MeshRequestError(f"Unsupported mesh protocol version: {version!r}.", status=400)

    claimed_node = envelope.get("node_id")
    model = envelope.get("model")
    prompt = envelope.get("prompt")
    stream = envelope.get("stream", False)
    max_tokens = envelope.get("max_tokens")
    temperature = envelope.get("temperature")
    nonce = envelope.get("nonce")
    timestamp = envelope.get("timestamp")
    signature = envelope.get("signature")

    if (
        not isinstance(claimed_node, str)
        or not _is_text(model)
        or not _is_text(prompt)
        or not isinstance(stream, bool)
        or not _is_max_tokens(max_tokens)
        or not _is_temperature(temperature)
        or not _is_token(nonce)
        or not _is_timestamp(timestamp)
        or not isinstance(signature, str)
    ):
        raise MeshRequestError("Malformed mesh request payload.", status=400)

    if claimed_node != node_id:
        raise MeshRequestError("Mesh request addressed to a different node.", status=401)

    age = (time.time() if now is None else now) - float(timestamp)
    if abs(age) > MAX_CLOCK_SKEW_SECONDS:
        raise MeshRequestError(
            f"Mesh request is outside the {MAX_CLOCK_SKEW_SECONDS:.0f}s freshness window.",
            status=401,
        )

    temperature = None if temperature is None else float(temperature)
    expected = _signature(
        token,
        node_id,
        nonce,
        float(timestamp),
        _body_digest(model, prompt, stream, max_tokens, temperature),
    )
    # A signature that is not even a printable ASCII token is a wrong signature (401,
    # as M-32c19b8cb6 settled), checked before `.encode()`: a lone surrogate there was
    # a UnicodeEncodeError, and compare_digest raises TypeError on a non-ASCII str.
    if not _is_token(signature) or not hmac.compare_digest(
        signature.encode("ascii"), expected.encode("ascii")
    ):
        raise MeshRequestError("Mesh request signature is not valid.", status=401)

    # Claimed only after the signature verifies, so an unauthenticated caller cannot
    # burn a nonce that a legitimate request would later need.
    if nonce_cache is not None and not nonce_cache.claim(nonce, float(timestamp)):
        raise MeshRequestError("Mesh request nonce has already been used.", status=401)

    return MeshInferenceRequest(
        node_id=node_id,
        model=model,
        prompt=prompt,
        stream=stream,
        nonce=nonce,
        max_tokens=max_tokens,
        temperature=temperature,
    )


# Domain separation: a reply signature can never be mistaken for a request signature,
# whose message has a different shape and no such prefix.
_REPLY_DOMAIN = "pi-mesh-reply/v1"


def _canonical_json(body: dict[str, Any]) -> str:
    """One serialisation both sides sign over, independent of key order or spacing."""
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _reply_signature(token: str, node_id: str, nonce: str, body: dict[str, Any]) -> str:
    message = f"{_REPLY_DOMAIN}\n{node_id}\n{nonce}\n{_canonical_json(body)}"
    return hmac.new(token.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def _signed(body: dict[str, Any], *, node_id: str, nonce: str, token: str) -> bytes:
    """Bind `body` to one request (its nonce) and one node (its token)."""
    if not token:
        # Fail closed: a node with no token cannot have verified the request either.
        raise MeshReplyError("Cannot sign a mesh reply without the node's token.")
    bound = {**body, "nonce": nonce}
    bound["sig"] = _reply_signature(token, node_id, nonce, bound)
    return json.dumps(bound).encode("utf-8")


def encode_result(model: str, response: str, *, node_id: str, nonce: str, token: str) -> bytes:
    """Encode the single, signed reply to a non-streaming request."""
    body = {"ok": True, "model": model, "response": response}
    return _signed(body, node_id=node_id, nonce=nonce, token=token)


def encode_chunk(index: int, chunk: str, *, node_id: str, nonce: str, token: str) -> bytes:
    """Encode one signed chunk of a streaming reply.

    Args:
        index: Position in the stream, from 0. Zenoh gives no ordering guarantee across
            replies, so the receiver uses this to notice reordering rather than assume
            it cannot happen. It is inside the signature, so it cannot be relabelled.
        chunk: The token text.
        node_id: This node's id.
        nonce: The verified request's nonce.
        token: This node's auth token, the HMAC key.
    """
    body = {"ok": True, "i": index, "chunk": chunk}
    return _signed(body, node_id=node_id, nonce=nonce, token=token)


def encode_done(*, node_id: str, nonce: str, token: str) -> bytes:
    """Encode the signed terminator of a streaming reply."""
    return _signed({"ok": True, "done": True}, node_id=node_id, nonce=nonce, token=token)


def encode_error(message: str, status: int = 500, *, node_id: str, nonce: str, token: str) -> bytes:
    """Encode a signed failure the node is reporting deliberately for a verified request.

    Distinct from sending nothing: a caller that receives this knows the node answered,
    so it must surface the error rather than retry over another transport.
    """
    body = {"ok": False, "status": status, "error": message}
    return _signed(body, node_id=node_id, nonce=nonce, token=token)


def encode_unsigned_error(message: str, status: int = 500) -> bytes:
    """Encode the refusal of a request that did not verify, or could not be served.

    Unsigned on purpose: signing a reply for an unverified request would hand anyone
    who can reach the queryable a signed reply for a nonce of their choosing. The
    Scheduler reads it as a node failure (502), which is what it is from its side.
    """
    return json.dumps({"ok": False, "status": status, "error": message}).encode("utf-8")


def verify_reply(
    payload: bytes | str, *, node_id: str, nonce: str, token: str | None
) -> dict[str, Any]:
    """Verify one reply against the request it must answer, and return its body.

    Args:
        payload: Raw reply payload.
        node_id: The node the request was addressed to.
        nonce: The nonce of the request the caller sent.
        token: That node's auth token. `None` or empty fails closed.

    Returns:
        The reply body without `nonce` and `sig`.

    Raises:
        MeshReplyError: Malformed, unsigned, bound to another request, or forged.
    """
    if not token:
        raise MeshReplyError("No token to verify the mesh reply with.")
    try:
        return _verify_reply(payload, node_id=node_id, nonce=nonce, token=token)
    except MeshReplyError:
        raise
    except Exception as exc:
        # Present but undecodable is a forged reply, never silence: whatever the
        # exception, it reaches the caller as MeshReplyError. Anything else escaped to
        # the drain's catch-all, read as "unavailable", and let the sender force the
        # HTTP fallback (decision D13). Total over Exception; BaseException propagates.
        raise MeshReplyError(f"Mesh reply cannot be verified: {type(exc).__name__}.") from exc


# A node signs only requests it verified, so an unsigned reply is a refusal. The usual
# cause in an otherwise working fleet is a mixed upgrade (docs/OPERATING.md).
_UNSIGNED_REPLY = (
    "Mesh reply is unsigned: the node refused the request without verifying it. "
    f"Likely a mesh protocol version mismatch (this side speaks v{PROTOCOL_VERSION}; "
    "nodes and the Scheduler must be upgraded together) or a wrong node token."
)


def _verify_reply(payload: bytes | str, *, node_id: str, nonce: str, token: str) -> dict[str, Any]:
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise MeshReplyError("Mesh reply is too large.")
    decoded = _decode_json(payload)
    if not isinstance(decoded, dict):
        raise MeshReplyError("Mesh reply is not a JSON object.")

    signature = decoded.pop("sig", None)
    if not _is_token(signature):
        # A fixed hint, never the reply's own text: unsigned content is not trusted.
        raise MeshReplyError(_UNSIGNED_REPLY)
    claimed_nonce = decoded.get("nonce")
    # Both are printable ASCII once `_is_token` holds, so the comparison cannot raise.
    if not _is_token(claimed_nonce) or not hmac.compare_digest(
        claimed_nonce.encode("ascii"), nonce.encode("utf-8")
    ):
        raise MeshReplyError("Mesh reply answers a different request.")
    expected = _reply_signature(token, node_id, nonce, decoded)
    if not hmac.compare_digest(signature.encode("ascii"), expected.encode("ascii")):
        raise MeshReplyError("Mesh reply signature is not valid.")
    del decoded["nonce"]
    return decoded
