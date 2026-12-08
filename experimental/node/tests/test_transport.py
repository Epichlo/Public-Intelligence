"""Unit and integration tests for the Transport layer."""

import asyncio
import importlib
import logging
import threading

import pytest
import zenoh
from node.models.sharding import TensorPayload

from experimental.node.transport import (
    BackpressuredReceiver,
    BackpressuredStreamRouter,
    SharedMemoryIPC,
)

logger = logging.getLogger(__name__)


def test_shared_memory_ipc_lifecycle() -> None:
    """Verify SharedMemoryIPC write, read, and cleanup lifecycle."""
    payload = b"hello shared memory zero copy payload"
    shm_name = SharedMemoryIPC.write_data(payload)

    try:
        assert shm_name.startswith("pi_shm_")

        # Read back data
        read_payload = SharedMemoryIPC.read_data(shm_name)
        assert read_payload == payload
    finally:
        # Clean up
        SharedMemoryIPC.cleanup(shm_name)

        # Attempting to read after cleanup should fail
        with pytest.raises(FileNotFoundError):
            SharedMemoryIPC.read_data(shm_name)


@pytest.mark.anyio
async def test_backpressured_stream_router_sliding_window() -> None:
    """Verify BackpressuredStreamRouter blocks when window capacity is full."""
    # Open local Zenoh session
    config = zenoh.Config()
    config.insert_json5("scouting/multicast/enabled", "false")
    # Named, not zenoh's default tcp/[::]:0, which an IPv6-less host cannot bind (D23).
    config.insert_json5("listen/endpoints", '["tcp/127.0.0.1:0"]')

    with zenoh.open(config) as session:
        session_id = "test-session-backpressure"
        router = BackpressuredStreamRouter(session_id, session, window_size=2)

        sent_chunks = []

        async def dummy_publish(chunk: bytes) -> None:
            sent_chunks.append(chunk)

        # Send 2 chunks (should complete instantly within the window size of 2)
        await router.send_chunk(b"chunk1", dummy_publish)
        await router.send_chunk(b"chunk2", dummy_publish)
        assert len(sent_chunks) == 2

        # Sending 3rd chunk should block because window is full
        send_task = asyncio.create_task(router.send_chunk(b"chunk3", dummy_publish))

        # Wait a short moment to ensure the task is running and blocked
        await asyncio.sleep(0.2)
        assert not send_task.done()
        assert len(sent_chunks) == 2

        # Simulate ACK from consumer (acknowledges sequence 1)
        router.receive_ack(1)

        # Wait for the task to unblock and finish
        await asyncio.wait_for(send_task, timeout=2.0)

        assert send_task.done()
        assert len(sent_chunks) == 3
        assert sent_chunks[2] == b"chunk3"

        router.stop()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "transport", ["experimental.node.transport", "experimental.scheduler.transport"]
)
async def test_local_shared_memory_over_zenoh_and_backpressure(transport: str) -> None:
    """A full window holds the sender until the real receiver's ACKs arrive over Zenoh.

    This used to send one chunk into a window of two, so the window never filled,
    decode the shm:// token with code written inside the test instead of
    BackpressuredReceiver, and assert on a list its own callback filled
    (M-1db40179b1, M-ef7c9132b5, M-6051621146, M-1b5d637d18). Run as written now, it
    found the router never woke: Zenoh delivers the ACK on its own thread, and
    asyncio.Event.set() from there does not wake the loop (M-9d3fffc63a). Both copies
    of the module are run, since the fix is in both.
    """
    module = importlib.import_module(transport)
    config = zenoh.Config()
    config.insert_json5("scouting/multicast/enabled", "false")
    # Named, not zenoh's default tcp/[::]:0, which an IPv6-less host cannot bind (D23).
    config.insert_json5("listen/endpoints", '["tcp/127.0.0.1:0"]')

    with zenoh.open(config) as session:
        session_id = f"test-session-shm-window-{transport.rsplit('.', 2)[-2]}"
        router = module.BackpressuredStreamRouter(session_id, session, window_size=2)
        receiver = module.BackpressuredReceiver(session_id, session)
        received: list[bytes] = []
        consumer_may_run = threading.Event()

        def on_chunk(data: bytes) -> None:
            # Held until the test has seen the window fill, so no ACK can arrive early.
            consumer_may_run.wait(5.0)
            received.append(data)

        receiver.start(on_chunk)
        await asyncio.sleep(0.1)
        try:
            tokens = [
                await router.send_chunk(b"one", is_local=True),
                await router.send_chunk(b"two", is_local=True),
            ]
            third = asyncio.create_task(router.send_chunk(b"three", is_local=True))
            await asyncio.sleep(0.3)
            assert not third.done(), "a full window did not hold the sender"
            assert router.ack_count == 0

            consumer_may_run.set()
            tokens.append(await asyncio.wait_for(third, timeout=3.0))
            # What crossed Zenoh was a shared-memory token, not the chunk itself: a
            # router that skipped shared memory still delivers the bytes, so only
            # this catches it.
            for token in tokens:
                assert token.startswith(b"shm://pi_shm_"), token
            deadline = asyncio.get_running_loop().time() + 3.0
            while router.ack_count < 3 and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.05)

            # Decoded by BackpressuredReceiver from shared memory, in order.
            assert received == [b"one", b"two", b"three"]
            # Counted by the ROUTER, from ACKs that crossed Zenoh.
            assert router.ack_count == 3
        finally:
            consumer_may_run.set()
            receiver.stop()
            router.stop()


@pytest.mark.anyio
async def test_send_tensor_payload_and_listener() -> None:
    """Verify send_tensor_payload and start_tensor_listener over Zenoh tensor topics."""
    config = zenoh.Config()
    config.insert_json5("scouting/multicast/enabled", "false")
    # Named, not zenoh's default tcp/[::]:0, which an IPv6-less host cannot bind (D23).
    config.insert_json5("listen/endpoints", '["tcp/127.0.0.1:0"]')

    with zenoh.open(config) as session:
        router = BackpressuredStreamRouter("tensor-router-session", session)
        receiver = BackpressuredReceiver("tensor-receiver-session", session)

        received_payloads: list[TensorPayload] = []

        async def on_payload(payload: TensorPayload) -> None:
            received_payloads.append(payload)

        sub = await receiver.start_tensor_listener("task-tp-1", 1, on_payload)
        await asyncio.sleep(0.1)

        send_payload = TensorPayload(
            task_id="task-tp-1",
            stage_index=0,
            target_stage_index=1,
            is_split_inference=True,
            tensor_type="intermediate_activation",
            data=b"activation-vector-bytes-1234",
            shape=[1, 4, 128],
            # Not the default: a serializer that dropped dtype restored "float32"
            # and passed (M-1c321c6254).
            dtype="float16",
            sequence_id=1,
        )

        await router.send_tensor_payload(send_payload)
        await asyncio.sleep(0.3)

        assert len(received_payloads) == 1
        restored = received_payloads[0]
        assert restored.task_id == "task-tp-1"
        assert restored.stage_index == 0
        assert restored.target_stage_index == 1
        assert restored.is_split_inference is True
        assert restored.tensor_type == "intermediate_activation"
        assert restored.data == b"activation-vector-bytes-1234"
        assert restored.shape == [1, 4, 128]
        assert restored.dtype == "float16"
        assert restored.sequence_id == 1

        try:
            if hasattr(sub, "undeclare"):
                sub.undeclare()
        except Exception:
            pass
        router.stop()
        receiver.stop()
