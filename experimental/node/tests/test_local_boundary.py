"""Unit tests for client/edge LocalBoundaryEngine."""

import struct
from typing import Any

import pytest
from node.models.sharding import TensorPayload

from experimental.node.local_boundary import LocalBoundaryEngine


def _greedy(engine: LocalBoundaryEngine, h: list[float]) -> int:
    """argmax over the LM head of the last hidden vector, computed independently."""
    logits = [sum(w * x for w, x in zip(row, h, strict=True)) for row in engine.lm_head_matrix]
    return max(range(engine.vocab_size), key=lambda i: logits[i])


def _activation(data: Any, hidden: int = 64) -> TensorPayload:
    return TensorPayload(
        task_id="task_unembed",
        stage_index=1,
        target_stage_index=2,
        is_split_inference=True,
        tensor_type="activation",
        data=data,
        shape=[1, 1, hidden],
        dtype="float32",
    )


def test_local_boundary_engine_initialization() -> None:
    """Verify LocalBoundaryEngine initializes local weights and vocabulary cleanly."""
    engine = LocalBoundaryEngine(model_id="test-model", vocab_size=1000, hidden_dim=128)
    assert engine.model_id == "test-model"
    assert engine.vocab_size == 1000
    assert engine.hidden_dim == 128
    assert len(engine.embedding_matrix) == 1000
    assert len(engine.embedding_matrix[0]) == 128
    assert len(engine.lm_head_matrix) == 1000
    assert len(engine.lm_head_matrix[0]) == 128


def test_embed_prompt_generation() -> None:
    """Verify embed_prompt tokenizes and computes H_0 Layer 0 activations."""
    engine = LocalBoundaryEngine(vocab_size=500, hidden_dim=64)
    prompt = "Hello Public Intelligence split inference boundary"

    payload = engine.embed_prompt(prompt, task_id="task_embed_001", target_stage_index=1)

    assert isinstance(payload, TensorPayload)
    assert payload.task_id == "task_embed_001"
    assert payload.stage_index == 0
    assert payload.target_stage_index == 1
    assert payload.is_split_inference is True
    assert payload.tensor_type == "activation"
    assert payload.dtype == "float32"

    num_tokens = len(prompt.lower().strip().split())
    assert payload.shape == [1, num_tokens, 64]

    assert isinstance(payload.data, list)
    assert len(payload.data) == num_tokens * 64

    # The values are the embedding rows of the prompt's own tokens, in order -- not
    # just the right count (M-c54fb3ecdd).
    expected: list[float] = []
    for tid in engine._tokenize(prompt):
        expected.extend(engine.embedding_matrix[tid % engine.vocab_size])
    assert payload.data == expected

    # Nothing of the prompt crosses: no field names it, no text field contains a word
    # of it, and the data are those rows rather than anything derived from the text.
    # The old check searched str(list_of_floats) for words, which passes whatever the
    # code does (M-85089f1fef).
    payload_dict = payload.model_dump()
    assert "prompt" not in payload_dict
    assert "messages" not in payload_dict
    text_fields = [v.lower() for v in payload_dict.values() if isinstance(v, str)]
    for word in prompt.lower().split():
        assert not [v for v in text_fields if word in v], (word, text_fields)


def test_embed_prompt_empty_fallback() -> None:
    """Verify embed_prompt handles empty or whitespace prompt gracefully."""
    engine = LocalBoundaryEngine(vocab_size=500, hidden_dim=64)
    payload = engine.embed_prompt("   ")

    assert payload.stage_index == 0
    assert payload.is_split_inference is True
    assert payload.shape[0] == 1
    assert payload.shape[1] >= 1
    assert payload.shape[2] == 64


def test_unembed_logits_list_data() -> None:
    """Verify unembed_logits processes list activation data cleanly."""
    engine = LocalBoundaryEngine(vocab_size=500, hidden_dim=64, seed=123)
    activation_vec = [0.05 * (i % 10) for i in range(64)]

    payload = TensorPayload(
        task_id="task_unembed_001",
        stage_index=1,
        target_stage_index=2,
        is_split_inference=True,
        tensor_type="activation",
        data=activation_vec,
        shape=[1, 1, 64],
        dtype="float32",
    )

    token_id, token_text = engine.unembed_logits(payload, temperature=0.0)

    assert isinstance(token_id, int)
    assert 0 <= token_id < 500
    assert isinstance(token_text, str)
    assert len(token_text) > 0
    # Greedy is the argmax of W_lm . h, not merely a token in range (M-fee0dc5d78).
    assert token_id == _greedy(engine, activation_vec)


def test_unembed_logits_bytes_data() -> None:
    """Packed float bytes decode to the floats that were packed.

    The engine reads native byte order unless the frame starts with the `PITP`
    header (experimental/node/local_boundary.py, `fmt = ... if data.startswith(b"PITP")`).
    This test used to pack big-endian ('>') with no header, so the engine decoded
    garbage, and with temperature 1.0 and type/range checks nothing noticed
    (M-235dd0cc54, M-6dc9a2b80c). Greedy decoding makes the decoded vector visible:
    the bytes must pick the same token as the same floats sent as a list.
    """
    engine = LocalBoundaryEngine(vocab_size=500, hidden_dim=64, seed=123)
    floats = [0.01 * i for i in range(64)]
    native = struct.pack(f"{64}f", *floats)

    from_bytes, _ = engine.unembed_logits(_activation(native), temperature=0.0)
    from_list, _ = engine.unembed_logits(_activation(floats), temperature=0.0)

    assert from_bytes == from_list == _greedy(engine, floats)

    # A big-endian body with no header is not these floats on a little-endian host;
    # pinned so the decoding rule above stays the one this test describes.
    if struct.pack("f", 1.0) != struct.pack(">f", 1.0):
        big_endian = struct.pack(f">{64}f", *floats)
        wrong, _ = engine.unembed_logits(_activation(big_endian), temperature=0.0)
        assert wrong != from_list


def test_unembed_logits_invalid_payload_raises() -> None:
    """Verify unembed_logits raises ValueError on corrupt activation payload data."""
    engine = LocalBoundaryEngine(vocab_size=500, hidden_dim=64)
    payload = TensorPayload(
        task_id="task_err",
        stage_index=1,
        target_stage_index=2,
        is_split_inference=True,
        tensor_type="activation",
        data=[],
        shape=[1, 1, 64],
        dtype="float32",
    )

    with pytest.raises(ValueError) as exc_info:
        engine.unembed_logits(payload)
    err_msg = str(exc_info.value).lower()
    assert "empty" in err_msg or "no floating point" in err_msg
