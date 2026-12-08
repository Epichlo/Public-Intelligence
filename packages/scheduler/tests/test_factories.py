"""The test factories mean what their signatures say."""

import pytest

from tests.factories import make_heartbeat


def test_busy_is_a_saturated_heartbeat() -> None:
    hb = make_heartbeat(busy=True)
    assert (hb.vram_available_gb, hb.cpu_utilization, hb.gpu_utilization, hb.queue_length) == (
        1.0,
        95.0,
        98.0,
        8,
    )


@pytest.mark.parametrize("field", ["vram", "cpu", "gpu", "queue"])
def test_busy_with_an_explicit_figure_is_refused(field: str) -> None:
    """`busy=True` used to overwrite these silently (M-6473dd0c94)."""
    with pytest.raises(ValueError, match=field):
        make_heartbeat(busy=True, **{field: 3})  # type: ignore[arg-type]  # name is parametrized


def test_explicit_figures_are_kept_when_not_busy() -> None:
    hb = make_heartbeat(vram=7.0, cpu=33.0, gpu=44.0, queue=2)
    assert (hb.vram_available_gb, hb.cpu_utilization, hb.gpu_utilization, hb.queue_length) == (
        7.0,
        33.0,
        44.0,
        2,
    )
