"""An older peer and a current one refuse each other cleanly; nothing is misparsed or retried.

Written for v1/v2; since PROTOCOL_VERSION 4 (the digest binds `max_tokens` from v3
and `temperature` from v4) the "current" side is v4 and the old one is still the v1
build below, which is the widest gap an operator can have.

PROTOCOL_VERSION 2 (M-2b51a5239e) changed the request body digest. Nodes and the
Scheduler must be upgraded together (docs/OPERATING.md, "Upgrading"). This pins what
an operator sees when they are not: the node refuses the request with its unsigned
error reply, the Scheduler reads that as a node failure (502), and no HTTP fallback
runs, because a reply that is present is never silence (decision D13).

The v1 peer is this module's own code loaded a second time with the two things v2
changed put back: the version number and the NUL-joined digest. Everything else --
reply signing included -- was the same in v1.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import sys
from types import ModuleType
from typing import Any

import pytest
from pi_shared import mesh_protocol as v2
from scheduler.core import mesh_inference_client as client_module
from scheduler.core.mesh_inference_client import (
    MeshInferenceClient,
    MeshNodeError,
    MeshUnavailableError,
)

NODE_ID = "node-mixed"
TOKEN = "mixed-version-token"


def _v1_body_digest(
    model: str,
    prompt: str,
    stream: bool,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> str:
    # v1 bound neither max_tokens (v3) nor temperature (v4); both are ignored here.
    material = f"{model}\0{prompt}\0{'1' if stream else '0'}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _load_v1() -> ModuleType:
    spec = importlib.util.spec_from_file_location("v1_mesh_protocol", v2.__file__)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass() looks its module up in sys.modules while the class is built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.PROTOCOL_VERSION = 1  # type: ignore[attr-defined]
    module._body_digest = _v1_body_digest  # type: ignore[attr-defined]
    return module


v1 = _load_v1()


def _node_answer(proto: ModuleType, payload: bytes) -> bytes:
    """What `ZenohInferenceServer` replies, given the protocol module it runs."""
    try:
        request = proto.verify_request(
            payload, node_id=NODE_ID, token=TOKEN, nonce_cache=proto.NonceCache()
        )
    except proto.MeshRequestError as e:
        return bytes(proto.encode_unsigned_error(str(e), status=e.status))
    return bytes(
        proto.encode_result(
            request.model, "served", node_id=NODE_ID, nonce=request.nonce, token=TOKEN
        )
    )


@pytest.mark.parametrize(
    ("scheduler", "node", "node_says"),
    [
        pytest.param(v2, v1, f"version: {v2.PROTOCOL_VERSION}", id="current-scheduler-v1-node"),
        pytest.param(v1, v2, "version: 1", id="v1-scheduler-current-node"),
    ],
)
def test_mixed_versions_refuse_each_other_with_an_unsigned_reply(
    scheduler: ModuleType, node: ModuleType, node_says: str
) -> None:
    request = scheduler.build_request(
        node_id=NODE_ID, model="llama3", prompt="hi", stream=False, token=TOKEN
    )
    raw = _node_answer(node, json.dumps(request).encode())

    # The node refused on the version field, before any digest was computed.
    body = json.loads(raw)
    assert body["ok"] is False and body["status"] == 400
    assert node_says in body["error"]
    assert "sig" not in body

    with pytest.raises(scheduler.MeshReplyError) as caught:
        scheduler.verify_reply(raw, node_id=NODE_ID, nonce=request["nonce"], token=TOKEN)
    assert "unsigned" in str(caught.value)


def test_the_unsigned_reply_error_hints_at_a_version_mismatch() -> None:
    """A fixed hint, not the reply's own text: the unsigned content is never trusted."""
    raw = v2.encode_unsigned_error("anything a stranger likes", status=400)
    with pytest.raises(v2.MeshReplyError) as caught:
        v2.verify_reply(raw, node_id=NODE_ID, nonce="n" * 32, token=TOKEN)
    message = str(caught.value)
    assert "protocol version" in message
    assert "upgraded together" in message
    assert "anything a stranger likes" not in message


def test_same_version_still_serves() -> None:
    """The control: the same harness with matching versions is a served reply."""
    for proto in (v1, v2):
        request = proto.build_request(
            node_id=NODE_ID, model="llama3", prompt="hi", stream=False, token=TOKEN
        )
        raw = _node_answer(proto, json.dumps(request).encode())
        body = proto.verify_reply(raw, node_id=NODE_ID, nonce=request["nonce"], token=TOKEN)
        assert body["response"] == "served"


class _OkReply:
    def __init__(self, raw: bytes) -> None:
        self.err = None
        self.ok = type("Sample", (), {})()
        self.ok.payload = type("Payload", (), {"to_bytes": lambda _self: raw})()


class _NodeSession:
    """A mesh session whose one queryable is a node running `proto`."""

    def __init__(self, proto: ModuleType) -> None:
        self.proto = proto

    def get(self, *args: Any, payload: bytes, **kwargs: Any) -> Any:
        return iter([_OkReply(_node_answer(self.proto, payload))])


@pytest.mark.parametrize("stream", [False, True])
def test_a_v2_scheduler_reports_a_v1_node_as_a_502_not_a_fallback(stream: bool) -> None:
    """The real client: MeshNodeError(502), never MeshUnavailableError (the fallback)."""

    async def go() -> None:
        client = MeshInferenceClient(_NodeSession(v1), first_reply_timeout=5.0)
        if stream:
            await client.open_stream(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="hi")
        else:
            await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="hi")

    with pytest.raises(MeshNodeError) as caught:
        asyncio.run(go())
    assert not isinstance(caught.value, MeshUnavailableError)
    assert caught.value.status == 502
    assert "protocol version" in str(caught.value)


def test_a_v1_scheduler_is_refused_by_a_v2_node(monkeypatch: pytest.MonkeyPatch) -> None:
    """The other direction, through the same client with v1's request builder."""
    monkeypatch.setattr(client_module, "build_request", v1.build_request)

    async def go() -> None:
        client = MeshInferenceClient(_NodeSession(v2), first_reply_timeout=5.0)
        await client.infer(node_id=NODE_ID, token=TOKEN, model="llama3", prompt="hi")

    with pytest.raises(MeshNodeError) as caught:
        asyncio.run(go())
    assert caught.value.status == 502
