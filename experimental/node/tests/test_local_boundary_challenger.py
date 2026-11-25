"""Empirical stress and validation test suite for LocalBoundaryEngine.

Authored by CHALLENGER 1 for Milestone M2 of Phase 4.6.
Tests token embedding generation, local LM Head unembedding, and sampling.
"""

import random
import struct
from typing import Any

import pytest
from node.models.sharding import TensorPayload

# Attempt to import LocalBoundaryEngine from node.core.local_boundary
try:
    from experimental.node.local_boundary import LocalBoundaryEngine

    LOCAL_BOUNDARY_AVAILABLE = True
except ImportError:
    LOCAL_BOUNDARY_AVAILABLE = False


def _greedy(engine: Any, h: list[float]) -> int:
    """argmax over the LM head of the last hidden vector, computed independently."""
    logits = [sum(w * x for w, x in zip(row, h, strict=True)) for row in engine.lm_head_matrix]
    return max(range(engine.vocab_size), key=lambda i: logits[i])


@pytest.fixture
def dummy_local_engine() -> Any:
    """Fixture to instantiate LocalBoundaryEngine if available."""
    if not LOCAL_BOUNDARY_AVAILABLE:
        pytest.fail("node.core.local_boundary.LocalBoundaryEngine missing")
    return LocalBoundaryEngine(vocab_size=1000, hidden_dim=128)


@pytest.mark.anyio
async def test_import_local_boundary_engine() -> None:
    """Verify LocalBoundaryEngine module and class exist and can be imported."""
    assert LOCAL_BOUNDARY_AVAILABLE, (
        "FAIL: node.core.local_boundary.LocalBoundaryEngine could not be imported."
    )


@pytest.mark.anyio
async def test_embed_prompt_shape_and_dtype() -> None:
    """Verify embed_prompt produces float32 activations."""
    if not LOCAL_BOUNDARY_AVAILABLE:
        pytest.fail("LocalBoundaryEngine missing")

    engine = LocalBoundaryEngine(vocab_size=1000, hidden_dim=128)
    prompt = "Hello world empirical challenge test"
    payload = engine.embed_prompt(prompt)

    assert isinstance(payload, TensorPayload)
    assert payload.is_split_inference is True
    assert payload.dtype == "float32"
    assert payload.stage_index == 0
    assert payload.tensor_type in ("activation", "intermediate_activation")
    assert len(payload.shape) == 3
    assert payload.shape[0] == 1
    assert payload.shape[2] == 128
    # One position per token of THIS prompt, and values that depend on it
    # (M-cb3ce8f09a: `shape[1] > 0` tied nothing to the input).
    assert payload.shape[1] == len(engine._tokenize(prompt))
    other = engine.embed_prompt("an entirely different request")
    assert other.data != payload.data

    # Data must be flat 1D list of floats equal to seq_len * hidden_dim
    assert isinstance(payload.data, list)
    expected_len = payload.shape[1] * payload.shape[2]
    assert len(payload.data) == expected_len


@pytest.mark.anyio
async def test_embed_prompt_zero_text_leakage() -> None:
    """Verify zero raw text or token IDs are exposed in the output TensorPayload."""
    if not LOCAL_BOUNDARY_AVAILABLE:
        pytest.fail("LocalBoundaryEngine missing")

    engine = LocalBoundaryEngine(vocab_size=1000, hidden_dim=128)
    secret_prompt = "CONFIDENTIAL_PASSPHRASE_12345_SECRET_PROMPT"
    payload = engine.embed_prompt(secret_prompt)

    # Check raw string representations of data and metadata
    payload_str = str(payload)
    assert secret_prompt not in payload_str
    assert "CONFIDENTIAL" not in payload_str
    assert payload.dtype == "float32"

    # Data must be activations, not text or token IDs. The old check had no branch
    # for a type other than bytes/list (M-5d0db4f979) and accepted `float(token_id)`
    # (M-4deabcef36): every item was only required to be a float.
    assert isinstance(payload.data, list), type(payload.data)
    assert payload.data and all(isinstance(item, float) for item in payload.data)
    token_ids = engine._tokenize(secret_prompt)
    assert not any(item.is_integer() for item in payload.data), (
        "integer-valued activations: token IDs cast to float would look like this"
    )
    assert payload.data[: len(token_ids)] != [float(t) for t in token_ids]
    assert not set(payload.data) & {float(t) for t in token_ids}


@pytest.mark.anyio
async def test_unembed_logits_temperature_sampling() -> None:
    """Verify LM Head unembedding computes logits & samples across temperatures."""
    if not LOCAL_BOUNDARY_AVAILABLE:
        pytest.fail("LocalBoundaryEngine missing")

    engine = LocalBoundaryEngine(vocab_size=1000, hidden_dim=128)

    seq_len = 5
    hidden_dim = 128
    # Seeded, and scaled so the top logit stands clear of the next: low temperature
    # must then reproduce the argmax, which a sampler ignoring temperature does not.
    rng = random.Random(5)
    activations = [20.0 * rng.uniform(-1.0, 1.0) for _ in range(seq_len * hidden_dim)]
    argmax = _greedy(engine, activations[-hidden_dim:])

    activation_payload = TensorPayload(
        task_id="task_m2_unembed_test",
        stage_index=2,
        target_stage_index=3,
        is_split_inference=True,
        tensor_type="activation",
        data=activations,
        shape=[1, seq_len, hidden_dim],
        dtype="float32",
    )

    # 1. Temperature = 0.0 (greedy / argmax) should be deterministic across calls
    t_id_1, t_text_1 = engine.unembed_logits(activation_payload, temperature=0.0)
    t_id_2, t_text_2 = engine.unembed_logits(activation_payload, temperature=0.0)

    assert isinstance(t_id_1, int)
    assert isinstance(t_text_1, str)
    assert 0 <= t_id_1 < 1000
    assert t_id_1 == t_id_2
    assert t_text_1 == t_text_2
    # ...and it is the argmax of the logits, not merely repeatable (M-7cdfe7e2a4).
    assert t_id_1 == argmax

    # 2. Positive temperatures sample, and the temperature is used (M-84601f1872):
    # near zero every draw is the argmax; very high, draws spread across the vocab.
    state = random.getstate()
    random.seed(1234)
    try:
        cold = [engine.unembed_logits(activation_payload, temperature=0.02)[0] for _ in range(30)]
        hot = [engine.unembed_logits(activation_payload, temperature=500.0)[0] for _ in range(30)]
    finally:
        random.setstate(state)
    assert cold == [argmax] * 30, cold
    assert len(set(hot)) > 10, hot
    for tid in hot:
        assert 0 <= tid < 1000


@pytest.mark.anyio
async def test_unembed_logits_bytes_payload() -> None:
    """Verify unembed_logits processes packed float bytes activation payloads."""
    if not LOCAL_BOUNDARY_AVAILABLE:
        pytest.fail("LocalBoundaryEngine missing")

    engine = LocalBoundaryEngine(vocab_size=1000, hidden_dim=128)

    hidden_dim = 128
    rng = random.Random(9)
    float_vector = [rng.uniform(-1.0, 1.0) for _ in range(hidden_dim)]
    packed_bytes = struct.pack(f"{hidden_dim}f", *float_vector)

    payload = TensorPayload(
        task_id="task_bytes_unembed",
        stage_index=2,
        target_stage_index=3,
        is_split_inference=True,
        tensor_type="activation",
        data=packed_bytes,
        shape=[1, 1, hidden_dim],
        dtype="float32",
    )

    # Greedy, so the decoded floats are visible: the packed vector must pick the
    # token its own floats pick (M-28ac42b1a0: type and range only, at temperature 1).
    token_id, token_text = engine.unembed_logits(payload, temperature=0.0)
    assert isinstance(token_id, int)
    assert isinstance(token_text, str)
    assert token_id == _greedy(engine, float_vector)


@pytest.mark.anyio
async def test_unembed_logits_rejects_non_split_payload_or_invalid_bytes() -> None:
    """Verify unembed_logits behavior when passed unaligned bytes."""
    if not LOCAL_BOUNDARY_AVAILABLE:
        pytest.fail("LocalBoundaryEngine missing")

    engine = LocalBoundaryEngine(vocab_size=1000, hidden_dim=128)

    non_split_payload = TensorPayload(
        task_id="task_non_split",
        stage_index=2,
        target_stage_index=3,
        is_split_inference=False,
        tensor_type="raw_text",
        # 16 bytes: four aligned floats. A 15-byte body failed the length check
        # whether or not the non-split payload was refused, so the test could not
        # tell the two apart (M-0179bcfb24).
        data=b"Raw text prompt!",
        shape=[],
        dtype="string",
    )

    with pytest.raises(ValueError, match="is_split_inference=True"):
        engine.unembed_logits(non_split_payload)

    unaligned = TensorPayload(
        task_id="task_unaligned",
        stage_index=2,
        target_stage_index=3,
        is_split_inference=True,
        tensor_type="activation",
        data=b"\x00" * 15,
        shape=[1, 1, 4],
        dtype="float32",
    )
    with pytest.raises(ValueError, match="bytes length is invalid"):
        engine.unembed_logits(unaligned)
