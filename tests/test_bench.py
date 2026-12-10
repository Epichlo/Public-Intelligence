"""`scripts/bench.py` must report what it measured, and refuse what it could not.

The README quotes its numbers. A decode rate computed over a reply of one token, or
a first token that never arrived, has no honest value, so the summary refuses those
samples instead of averaging a zero or a division by a near-zero into the table.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_bench() -> ModuleType:
    """Import scripts/bench.py, which is not an installed package."""
    path = REPO_ROOT / "scripts" / "bench.py"
    spec = importlib.util.spec_from_file_location("bench", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["bench"] = module
    spec.loader.exec_module(module)
    return module


bench = _load_bench()


def test_summary_reports_median_first_token_and_decode_rate() -> None:
    samples = [
        bench.Sample(ttft_s=0.2, total_s=2.2, tokens=21),  # 20 tokens in 2.0 s: 10 tok/s
        bench.Sample(ttft_s=0.4, total_s=4.4, tokens=21),  # 5 tok/s
        bench.Sample(ttft_s=0.3, total_s=1.3, tokens=21),  # 20 tok/s
    ]
    summary = bench.summarise(samples)
    assert summary["runs"] == 3
    assert summary["ttft_ms_median"] == pytest.approx(300)
    assert summary["decode_tok_s_median"] == pytest.approx(10)


def test_a_reply_too_short_to_time_is_refused() -> None:
    with pytest.raises(ValueError, match="fewer than 2 tokens"):
        bench.summarise([bench.Sample(ttft_s=0.2, total_s=0.2, tokens=1)])


def test_no_samples_is_refused_not_reported_as_zero() -> None:
    with pytest.raises(ValueError, match="no samples"):
        bench.summarise([])


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('data: {"choices":[{"delta":{"content":"Hi"}}]}', "Hi"),
        ('data: {"choices":[{"delta":{"role":"assistant"}}]}', None),
        ('data: {"choices":[]}', None),
        ("data: [DONE]", None),
        (": keep-alive", None),
        ("", None),
    ],
)
def test_delta_text_reads_only_content_deltas(line: str, expected: str | None) -> None:
    assert bench.delta_text(line) == expected
