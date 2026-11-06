"""Apple Silicon Metal Unified Memory hardware profiler."""

import logging
import os
import shutil
import subprocess
import sys
from typing import Any

import psutil

logger = logging.getLogger(__name__)

# sysctl answers instantly; a hang means something is wrong, not slow.
_PROBE_TIMEOUT_SECONDS = 5


def _sysctl(sysctl: str, key: str) -> str:
    # Resolved path, list argv, no shell, bounded wait -- as hardware.py does for ioreg.
    proc = subprocess.run(
        [sysctl, "-n", key],
        capture_output=True,
        text=True,
        check=False,
        timeout=_PROBE_TIMEOUT_SECONDS,
    )
    return proc.stdout.strip()


def detect_apple_silicon_hardware() -> dict[str, Any]:
    """Detect Apple Silicon M1/M2/M3/M4 chip generation and Unified Memory.

    Returns:
        Dict containing is_apple_silicon, chip_family, unified_memory_gb, and metal_supported.
    """
    result: dict[str, Any] = {
        "is_apple_silicon": False,
        "chip_family": "Unknown",
        "unified_memory_gb": 0.0,
        "metal_supported": False,
    }

    if sys.platform != "darwin":
        return result

    sysctl = shutil.which("sysctl")
    if not sysctl:
        logger.debug("sysctl not found on PATH; Apple Silicon probe skipped")
        return result

    try:
        brand = _sysctl(sysctl, "machdep.cpu.brand_string")
        if "Apple" in brand or os.uname().machine == "arm64":
            result["is_apple_silicon"] = True
            result["chip_family"] = brand if brand else "Apple Silicon ARM64"
            result["metal_supported"] = True

            mem = _sysctl(sysctl, "hw.memsize")
            if mem.isdigit():
                result["unified_memory_gb"] = round(int(mem) / (1024**3), 2)
            else:
                # Unified memory IS system RAM, so psutil's total is the same figure.
                # Leaving 0.0 made a confirmed Apple Silicon host advertise cpu-only,
                # silently (M-026874c54a).
                logger.warning("sysctl hw.memsize unreadable (%r); using total RAM", mem)
                result["unified_memory_gb"] = round(psutil.virtual_memory().total / (1024**3), 2)
    except (OSError, subprocess.SubprocessError) as e:
        logger.debug("Apple Silicon probe via sysctl failed: %s", e)

    return result
