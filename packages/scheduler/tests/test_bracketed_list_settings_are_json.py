"""A bracketed list setting must be JSON (twin of the node's M-868c76fda4).

`[tcp/a:7447,tcp/b:7447]` used to become ONE element with the brackets in it, so a
bootstrap list or CORS allowlist silently held a single unusable entry.
"""

from __future__ import annotations

import pytest

from scheduler.core.config import Settings


def test_a_bracketed_value_that_is_not_json_is_refused() -> None:
    with pytest.raises(ValueError, match="JSON"):
        Settings.parse_string_list("[tcp/a:7447,tcp/b:7447]")


def test_json_and_comma_lists_still_parse() -> None:
    assert Settings.parse_string_list('["tcp/a:7447","tcp/b:7447"]') == [
        "tcp/a:7447",
        "tcp/b:7447",
    ]
    assert Settings.parse_string_list("tcp/a:7447, tcp/b:7447") == ["tcp/a:7447", "tcp/b:7447"]
