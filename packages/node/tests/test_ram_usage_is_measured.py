"""Telemetry's RAM figure is measured the way the heartbeat measures it, or is zero.

Audit findings:
- M-563df9205e: on macOS only free and speculative pages counted as free, so inactive
  and file-backed cache counted as used, while Linux subtracted Cached and Buffers --
  two platforms, two meanings of "used", and neither the heartbeat's (psutil).
- M-0a0d680676 / M-297eeb941e: a failed read returned a made-up 8 GiB, logged at
  debug. A node that cannot read its memory now says so and reports 0, as the CPU
  probe already did ("report zero rather than invent a number").
- M-75ccb52da3: the macOS read ran two subprocesses (up to 5 s each) synchronously on
  the event loop that publishes telemetry. psutil reads it with one system call.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from types import SimpleNamespace
from typing import Any, NoReturn

import pytest

from node.core import telemetry


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_used_is_total_minus_available_on_every_platform(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    gib = 1024**3
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(
        "node.core.telemetry.psutil.virtual_memory",
        lambda: SimpleNamespace(total=64 * gib, available=40 * gib),
    )

    def refuse(*_a: Any, **_k: Any) -> NoReturn:
        raise AssertionError("the RAM probe spawned a process")

    monkeypatch.setattr(subprocess, "run", refuse)
    assert telemetry.get_ram_usage_bytes() == 24 * gib


def test_a_failed_read_is_zero_and_says_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken() -> NoReturn:
        raise OSError("no /proc")

    monkeypatch.setattr("node.core.telemetry.psutil.virtual_memory", broken)
    with caplog.at_level(logging.WARNING, logger=telemetry.logger.name):
        assert telemetry.get_ram_usage_bytes() == 0
    assert "RAM" in caplog.text
