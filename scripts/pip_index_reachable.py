#!/usr/bin/env python3
"""Exit 0 if pip's package index answers, 1 if it cannot be reached.

The gate's real-installer step (`scripts/verify_install.sh`) installs packages, so it
needs an index. Offline, that step failing says nothing about the code, and the gate
recorded it as a FAIL. With this pre-check, an unreachable index makes the step
`UNVERIFIED: no package index reachable` -- never PASS, and never FAIL. A reachable
index whose install then fails is still a FAIL.

The index is the one pip would use: `PIP_INDEX_URL`, else pip's configured
`index-url`, else PyPI. `PIP_NO_INDEX` set means pip has no index at all. ANY HTTP
answer, a 404 included, counts as reachable: this asks whether the network path
works, and erring towards "reachable" can only turn an UNVERIFIED into a FAIL.

    scripts/pip_index_reachable.py [--timeout SECONDS]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_INDEX = "https://pypi.org/simple/"


def _configured_index() -> str:
    """pip's configured index-url, or "" when it has none."""
    for key in ("global.index-url", "install.index-url"):
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "config", "get", key],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    return ""


def index_url() -> str | None:
    """The index pip would dial, or None when pip is told to use no index."""
    if os.environ.get("PIP_NO_INDEX", "").strip().lower() not in ("", "0", "false", "no", "off"):
        return None
    return os.environ.get("PIP_INDEX_URL", "").strip() or _configured_index() or DEFAULT_INDEX


def reachable(url: str, timeout: float) -> tuple[bool, str]:
    """Whether `url` gives any HTTP answer within `timeout`, and what was seen."""
    if urllib.parse.urlsplit(url).scheme.lower() not in ("http", "https"):
        return False, f"index {url!r} is not an http(s) URL"
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return True, f"index {url} answered HTTP {response.status}"
    except urllib.error.HTTPError as error:
        return True, f"index {url} answered HTTP {error.code}"
    except (urllib.error.URLError, OSError, ValueError) as error:
        return False, f"index {url} unreachable: {error}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args(argv)
    url = index_url()
    if url is None:
        print("no package index: PIP_NO_INDEX is set")
        return 1
    ok, detail = reachable(url, args.timeout)
    print(detail)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
