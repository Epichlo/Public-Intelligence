"""What scripts/economics.py says about its own numbers is checked, not asserted.

- M-3c782ac2ec / M-029a93f61d: "even a permanently saturated node cannot amortise the
  hardware" was printed from a check that uses SINGLE-STREAM throughput. A saturated,
  continuously batched node does break even at the default prices (about $0.04 per
  1M tokens against $0.15), so the claim was false as worded.
- M-3e4b6f929d: "a 2x error in every input does not change the answer" had nothing
  behind it, and it is false when every input errs at once in the worst direction
  (18 of 1024 combinations flip the verdict). A 2x error in any ONE input does not.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("economics_claims", ROOT / "scripts/economics.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


E = _load()
A = E.Assumptions()
FIELDS = [f.name for f in dataclasses.fields(A)]


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("factor", [0.5, 2.0])
def test_a_2x_error_in_any_one_input_keeps_the_verdict(field: str, factor: float) -> None:
    moved = dataclasses.replace(A, **{field: getattr(A, field) * factor})
    assert E.verdict(moved) == E.verdict(A)


def test_the_comment_claims_only_what_is_checked() -> None:
    source = (ROOT / "scripts/economics.py").read_text(encoding="utf-8")
    assert "2x error in every input" not in source
    assert "2x error in any one input" in source


def test_unreachable_names_single_stream_not_saturation(capsys: pytest.CaptureFixture[str]) -> None:
    saturated = dataclasses.replace(
        A, utilisation=1.0, tokens_per_second_single_stream=A.tokens_per_second_batched
    )
    # The premise: a saturated batched node DOES break even here.
    assert E.fully_loaded_cost(saturated) < A.commodity_api_usd_per_1m_tokens
    assert E.breakeven_utilisation(A) is None
    E.main([])
    out = capsys.readouterr().out
    assert "UNREACHABLE" in out
    assert "saturated node" not in out
    assert "single-stream" in out
    assert "permanently saturated" not in (E.breakeven_utilisation.__doc__ or "")
