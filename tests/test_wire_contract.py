"""The Node and the Scheduler must agree on what goes over the wire.

`Node.NodeInfo` and `Scheduler.Node` are two independently-defined pydantic models
in two separate git repositories that describe the same registration payload. The
same is true of the two `Heartbeat` models. Nothing checked that they agreed --
the only thing keeping them compatible was whoever last edited one remembering to
edit the other.

That seam was modified twice in two days (roadmap 1.2 added `gpu`, 1.3 changed what
the heartbeat carries) and both times it worked only because it was kept in sync by
hand. The failure mode it protects against is the expensive kind: green unit tests
on both sides, and a 422 the first time a real node registers.

These tests build a payload with the **Node's own serialiser** and feed it to the
**Scheduler's own model**. Reimplementing either side here would only prove this
file agrees with itself.

This is the root suite because it is the only interpreter where both `node` and
`scheduler` import.
"""

import asyncio
import json
import queue
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from node.clients.scheduler import (
    build_heartbeat_payload,
    build_model_catalogue_payload,
    build_registration_payload,
)
from node.core.hardware import detect_gpu, detect_host_metrics, detect_ram_total_gb
from node.models import GPUInfo, Heartbeat, ModelInfo, NodeInfo
from pydantic import ValidationError
from scheduler.models.heartbeat import Heartbeat as SchedulerHeartbeat
from scheduler.models.node import ModelCatalogueUpdate as SchedulerCatalogueUpdate
from scheduler.models.node import Node as SchedulerNode


def _node_info(**overrides: object) -> NodeInfo:
    defaults: dict[str, object] = {
        "node_id": "contract-node",
        "hostname": "node.local",
        "region": "us-east",
        "ip_address": "192.168.1.50",
        "cpu_cores": 8,
        "ram_total_gb": 32.0,
        "gpu": GPUInfo(
            name="NVIDIA GeForce RTX 4090",
            vram_total_gb=24.0,
            vram_available_gb=20.0,
        ),
        "available_models": [
            ModelInfo(name="llama3-8b", size_gb=4.7, family="llama", context_length=8192)
        ],
    }
    defaults.update(overrides)
    return NodeInfo(**defaults)  # type: ignore[arg-type]


def _heartbeat(**overrides: object) -> Heartbeat:
    defaults: dict[str, object] = {
        "node_id": "contract-node",
        "timestamp": datetime.now(UTC),
        "queue_length": 3,
        "cpu_utilization": 41.5,
        "ram_available_gb": 12.25,
        "gpu_utilization": 62.0,
        "vram_available_gb": 9.5,
    }
    defaults.update(overrides)
    return Heartbeat(**defaults)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Registration
# --------------------------------------------------------------------------


def test_registration_payload_satisfies_the_scheduler_model() -> None:
    """What the Node sends must be what the Scheduler accepts."""
    payload = build_registration_payload(_node_info())

    node = SchedulerNode.model_validate(payload)

    assert node.node_id == "contract-node"
    assert node.gpu.name == "NVIDIA GeForce RTX 4090"
    assert node.gpu.vram_total_gb == 24.0
    assert node.cpu_cores == 8
    assert node.ram_total_gb == 32.0


def test_registration_flattens_models_to_the_names_the_scheduler_expects() -> None:
    """NodeInfo carries ModelInfo objects; Scheduler.Node takes bare names."""
    payload = build_registration_payload(
        _node_info(
            available_models=[
                ModelInfo(name="llama3-8b", size_gb=4.7, family="llama", context_length=8192),
                ModelInfo(name="mistral-7b", size_gb=4.1, family="mistral", context_length=8192),
            ]
        )
    )

    assert payload["available_models"] == ["llama3-8b", "mistral-7b"]
    assert SchedulerNode.model_validate(payload).available_models == ["llama3-8b", "mistral-7b"]


def test_cpu_only_node_registration_crosses_the_boundary() -> None:
    """The honest 0 GB case must survive the round trip, not 422.

    `GPUInfo.vram_total_gb` was `gt=0` on the Scheduler until roadmap 1.2, which
    only ever passed because every node hardcoded 16 GB.
    """
    payload = build_registration_payload(
        _node_info(gpu=GPUInfo(name="cpu-only", vram_total_gb=0.0, vram_available_gb=0.0))
    )

    node = SchedulerNode.model_validate(payload)

    assert node.gpu.vram_total_gb == 0.0
    assert node.gpu.name == "cpu-only"


def test_node_with_no_models_registers() -> None:
    """A node whose Ollama was unreachable advertises nothing and still registers."""
    payload = build_registration_payload(_node_info(available_models=[]))

    assert SchedulerNode.model_validate(payload).available_models == []


@pytest.mark.anyio
async def test_a_payload_built_from_this_machine_is_accepted() -> None:
    """The real detection path, not a fixture, must produce an acceptable payload.

    Catches a whole-pipeline mismatch that hand-built fixtures cannot: if
    `detect_gpu` ever returned a shape the Scheduler rejects -- a negative value, a
    name it will not take -- every unit test would still pass.
    """
    payload = build_registration_payload(
        _node_info(gpu=await detect_gpu(), ram_total_gb=detect_ram_total_gb())
    )

    node = SchedulerNode.model_validate(payload)

    assert node.gpu.vram_total_gb >= 0.0
    assert node.ram_total_gb > 0.0


# --------------------------------------------------------------------------
# Heartbeat
# --------------------------------------------------------------------------


def test_heartbeat_payload_satisfies_the_scheduler_model() -> None:
    """The Scheduler's Heartbeat requires a `status` the Node's model lacks."""
    payload = build_heartbeat_payload(_heartbeat())

    hb = SchedulerHeartbeat.model_validate(payload)

    assert hb.node_id == "contract-node"
    assert hb.queue_length == 3
    assert hb.cpu_utilization == 41.5
    assert hb.vram_available_gb == 9.5
    assert hb.status == "online"


def test_heartbeat_without_injected_status_is_rejected() -> None:
    """Pins *why* build_heartbeat_payload exists.

    If someone simplifies it to a plain `model_dump()`, this fails rather than the
    breakage surfacing as a 422 against a live Scheduler.
    """
    raw = _heartbeat().model_dump(mode="json")

    with pytest.raises(ValidationError, match="status"):
        SchedulerHeartbeat.model_validate(raw)


@pytest.mark.anyio
async def test_measured_metrics_produce_an_acceptable_heartbeat() -> None:
    """Real measured values from this host must cross the boundary.

    Roadmap 1.3 changed every one of these from a constant to a measured figure.
    An out-of-range reading -- a driver reporting >100% utilisation, a negative
    free-VRAM figure -- would be rejected here rather than in production.
    """
    metrics = await detect_host_metrics()
    payload = build_heartbeat_payload(
        _heartbeat(
            cpu_utilization=metrics.cpu_utilization,
            ram_available_gb=metrics.ram_available_gb,
            gpu_utilization=metrics.gpu_utilization,
            vram_available_gb=metrics.vram_available_gb,
        )
    )

    hb = SchedulerHeartbeat.model_validate(payload)

    assert 0.0 <= hb.cpu_utilization <= 100.0
    assert 0.0 <= hb.gpu_utilization <= 100.0
    assert hb.vram_available_gb >= 0.0


# --------------------------------------------------------------------------
# Model catalogue refresh
# --------------------------------------------------------------------------


def test_catalogue_payload_satisfies_the_scheduler_model() -> None:
    """What a refresh pushes must be what `PUT /nodes/{id}/models` accepts."""
    payload = build_model_catalogue_payload(
        [
            ModelInfo(name="llama3-8b", size_gb=4.7, family="llama", context_length=8192),
            ModelInfo(name="mistral-7b", size_gb=4.1, family="mistral", context_length=8192),
        ]
    )

    update = SchedulerCatalogueUpdate.model_validate(payload)

    assert update.available_models == ["llama3-8b", "mistral-7b"]


def test_empty_catalogue_crosses_the_boundary() -> None:
    """A node that has removed every model must be able to say so, not 422.

    This is a real state -- `ollama rm` of the last model -- and rejecting it would
    leave the Scheduler advertising models the node cannot serve, which is the
    failure roadmap 1.4 exists to close.
    """
    update = SchedulerCatalogueUpdate.model_validate(build_model_catalogue_payload([]))

    assert update.available_models == []


def test_catalogue_and_registration_flatten_models_identically() -> None:
    """The two paths that send a catalogue must not disagree about its shape.

    Registration and refresh both carry the same information. If one ever sent
    `[{"name": ...}]` while the other sent `["..."]`, a node would advertise
    correctly at startup and 422 on its first refresh -- or worse, the reverse.
    """
    models = [
        ModelInfo(name="llama3-8b", size_gb=4.7, family="llama", context_length=8192),
        ModelInfo(name="qwen2-7b", size_gb=4.4, family="qwen2", context_length=32768),
    ]

    from_registration = build_registration_payload(_node_info(available_models=models))
    from_refresh = build_model_catalogue_payload(models)

    assert from_registration["available_models"] == from_refresh["available_models"]


def test_every_scheduler_required_catalogue_field_is_supplied() -> None:
    """Same guard as registration and heartbeat, for the refresh payload."""
    supplied = set(build_model_catalogue_payload([]))
    required = {
        name for name, f in SchedulerCatalogueUpdate.model_fields.items() if f.is_required()
    }

    assert required <= supplied, (
        f"Scheduler.ModelCatalogueUpdate requires {sorted(required - supplied)}, "
        "which the Node never sends."
    )


# --------------------------------------------------------------------------
# Field-level drift
# --------------------------------------------------------------------------


def test_every_scheduler_required_field_is_supplied_by_the_node() -> None:
    """Adding a required field to Scheduler.Node must fail here, not in production.

    The failure this catches is asymmetric and quiet: the Scheduler's tests pass
    (they build the model directly), the Node's tests pass (they never see the
    Scheduler's model), and only a real registration 422s.
    """
    supplied = set(build_registration_payload(_node_info()))
    required = {name for name, f in SchedulerNode.model_fields.items() if f.is_required()}

    assert required <= supplied, (
        f"Scheduler.Node requires {sorted(required - supplied)}, which the Node never sends. "
        "Add it to NodeInfo/build_registration_payload, or give it a default."
    )


def test_every_scheduler_required_heartbeat_field_is_supplied() -> None:
    """Same guard for the heartbeat contract."""
    supplied = set(build_heartbeat_payload(_heartbeat()))
    required = {name for name, f in SchedulerHeartbeat.model_fields.items() if f.is_required()}

    assert required <= supplied, (
        f"Scheduler.Heartbeat requires {sorted(required - supplied)}, which the Node never sends."
    )


# --- mesh replies (decision D13) ---------------------------------------------


class _Payload:
    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    def to_bytes(self) -> bytes:
        return self._raw


class _NodeQuery:
    """What the node's queryable receives; its replies go straight to the Scheduler."""

    def __init__(
        self,
        payload: bytes,
        out: "queue.Queue[object]",
        transform: Callable[[bytes], bytes] | None = None,
    ) -> None:
        self.payload = _Payload(payload)
        self._out = out
        self._transform = transform

    def reply(self, key_expr: str, payload: bytes) -> None:
        # The transform is what an attacker on the path does to a reply the node
        # really sent: the node's own signing is untouched.
        if self._transform is not None:
            payload = self._transform(payload)
        sample = type("Sample", (), {"payload": _Payload(payload)})()
        self._out.put(type("Reply", (), {"ok": sample, "err": None})())


class _Bridge:
    """A Zenoh stand-in joining the Scheduler's real client to the node's real server.

    `get` hands the Scheduler's encoded request to the node's queryable callback and
    returns an iterator over whatever the node replies, ending once it has finished.
    """

    def __init__(self, transform: Callable[[bytes], bytes] | None = None) -> None:
        self.callback: object = None
        self.server: object = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._transform = transform

    def declare_queryable(self, key_expr: str, callback: object, **_: object) -> object:
        self.callback = callback
        return type("Queryable", (), {"undeclare": lambda self: None})()

    def get(self, selector: str, *args: object, **kwargs: Any) -> object:
        out: queue.Queue[object] = queue.Queue()
        self.callback(_NodeQuery(kwargs["payload"], out, self._transform))  # type: ignore[operator]
        done = asyncio.run_coroutine_threadsafe(
            self.server.wait_for_inflight(timeout=5.0),  # type: ignore[attr-defined]
            asyncio.get_running_loop(),
        )
        end = object()
        done.add_done_callback(lambda _f: out.put(end))

        def replies() -> object:
            while (item := out.get(timeout=5.0)) is not end:
                yield item

        return replies()


class _Ollama:
    async def generate(self, request: object) -> object:
        from node.models import InferenceResponse

        return InferenceResponse(model="llama3", response="from the real node")

    async def generate_stream(self, request: object) -> object:
        for chunk in ("a", "b", "c"):
            yield chunk


async def _wired(
    node_token: str, transform: Callable[[bytes], bytes] | None = None
) -> tuple[object, object]:
    from node.clients.mesh_inference_server import ZenohInferenceServer
    from node.core.configuration import Settings as NodeSettings
    from scheduler.core.mesh_inference_client import MeshInferenceClient

    bridge = _Bridge(transform)
    server = ZenohInferenceServer(
        NodeSettings(node_id="contract-node", network_auth_token=node_token), bridge, _Ollama()
    )
    server.start()
    bridge.server = server
    return MeshInferenceClient(bridge, first_reply_timeout=5.0), server


@pytest.mark.asyncio
async def test_a_node_signed_mesh_reply_is_accepted_by_the_scheduler() -> None:
    client, server = await _wired("contract-token")
    result = await client.infer(  # type: ignore[attr-defined]
        node_id="contract-node", token="contract-token", model="llama3", prompt="q"
    )
    server.stop()  # type: ignore[attr-defined]
    assert result == {"model": "llama3", "response": "from the real node"}


@pytest.mark.asyncio
async def test_a_node_signed_mesh_stream_is_accepted_by_the_scheduler() -> None:
    client, server = await _wired("contract-token")
    stream = await client.open_stream(  # type: ignore[attr-defined]
        node_id="contract-node", token="contract-token", model="llama3", prompt="q"
    )
    chunks = [chunk async for chunk in stream]
    server.stop()  # type: ignore[attr-defined]
    assert chunks == ["a", "b", "c"]


@pytest.mark.asyncio
async def test_a_reply_signed_with_a_token_the_scheduler_does_not_hold_is_a_502() -> None:
    """The Scheduler verifies with the credential IT holds for the node, nothing else."""
    from scheduler.core.mesh_inference_client import MeshNodeError

    client, server = await _wired("the-node-was-rekeyed")
    with pytest.raises(MeshNodeError) as excinfo:
        await client.infer(  # type: ignore[attr-defined]
            node_id="contract-node", token="contract-token", model="llama3", prompt="q"
        )
    server.stop()  # type: ignore[attr-defined]
    assert excinfo.value.status == 502


@pytest.mark.parametrize("attack", ["tampered-after-signing", "re-signed-with-another-key"])
@pytest.mark.asyncio
async def test_a_reply_the_node_signed_then_altered_on_the_path_is_a_502(attack: str) -> None:
    """The signature check itself, reached: the node ACCEPTS the request and signs.

    The wrong-token case above never gets this far -- the node refuses the request
    first and sends an unsigned refusal, so it only proves an unsigned reply is
    rejected. Here the same token is on both sides, the node signs a real result,
    and only then is the reply altered.
    """
    from pi_shared.mesh_protocol import encode_result
    from scheduler.core.mesh_inference_client import MeshNodeError

    seen: list[dict[str, Any]] = []

    def alter(raw: bytes) -> bytes:
        body: dict[str, Any] = json.loads(raw)
        seen.append(dict(body))
        if attack == "tampered-after-signing":
            body["response"] = "words the node never said"
            return json.dumps(body).encode("utf-8")
        return encode_result(
            body["model"],
            "words the node never said",
            node_id="contract-node",
            nonce=body["nonce"],
            token="a-key-the-scheduler-does-not-hold",
        )

    client, server = await _wired("contract-token", alter)
    with pytest.raises(MeshNodeError) as excinfo:
        await client.infer(  # type: ignore[attr-defined]
            node_id="contract-node", token="contract-token", model="llama3", prompt="q"
        )
    server.stop()  # type: ignore[attr-defined]

    assert seen and seen[0].get("ok") is True and "sig" in seen[0], (
        f"the node did not accept and sign the request, so nothing reached the "
        f"signature check: {seen}"
    )
    assert excinfo.value.status == 502
    assert "signature is not valid" in str(excinfo.value)
