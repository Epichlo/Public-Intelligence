"""Unit and integration tests for Node Phase 4.9 Apple Silicon hardware profiler."""

import pytest

from node.core import apple_silicon
from node.core.apple_silicon import detect_apple_silicon_hardware


def test_detect_apple_silicon_hardware() -> None:
    """Verify Apple Silicon hardware detection helper keys and structure."""
    info = detect_apple_silicon_hardware()

    assert isinstance(info, dict)
    assert "is_apple_silicon" in info
    assert "chip_family" in info
    assert "unified_memory_gb" in info
    assert "metal_supported" in info


def test_detection_reports_what_sysctl_says(monkeypatch: pytest.MonkeyPatch) -> None:
    """Controlled inputs, checked values (M-7026caf35d, M-66329d6d6d).

    The test above runs on whatever host it lands on and checks only key names, so
    placeholder values for every key passed it.
    """
    monkeypatch.setattr("node.core.apple_silicon.sys.platform", "darwin")
    monkeypatch.setattr("node.core.apple_silicon.shutil.which", lambda name: "/usr/sbin/sysctl")
    answers = {"machdep.cpu.brand_string": "Apple M3 Max", "hw.memsize": str(36 * 1024**3)}
    monkeypatch.setattr(apple_silicon, "_sysctl", lambda _s, key: answers[key])

    assert detect_apple_silicon_hardware() == {
        "is_apple_silicon": True,
        "chip_family": "Apple M3 Max",
        "unified_memory_gb": 36.0,
        "metal_supported": True,
    }


def test_detection_off_darwin_reports_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("node.core.apple_silicon.sys.platform", "linux")

    def _must_not_run(_s: str, key: str) -> str:
        raise AssertionError(f"sysctl {key} probed off darwin")

    monkeypatch.setattr(apple_silicon, "_sysctl", _must_not_run)

    assert detect_apple_silicon_hardware() == {
        "is_apple_silicon": False,
        "chip_family": "Unknown",
        "unified_memory_gb": 0.0,
        "metal_supported": False,
    }
