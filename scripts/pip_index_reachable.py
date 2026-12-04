#!/usr/bin/env python3
"""Ask pip itself whether the package index the installer will use is reachable.

The gate's real-installer step (`scripts/verify_install.sh`) runs `install.sh`, which
pip-installs. Offline, that step failing says nothing about the code. So the gate
asks this first, and it answers with an exit code:

    0  pip fetched a package from its index: run the step (a failed install is FAIL)
    1  pip failed, and EVERY index fetch failed to open a connection: UNVERIFIED
    2  anything else -- TLS failure, 401/403/404/5xx, PIP_NO_INDEX, a malformed URL,
       no pip, a crash, an output this does not recognise: the gate records FAIL

This used to dial the index with its own urllib code: a second implementation of
pip's config, credential and CA handling, and each place they differed could turn a
broken install into an UNVERIFIED (an index set in a pip.conf section it did not
read, a credentialed URL urllib raised InvalidURL on, a CA store pip does not use).
Now the probe IS pip -- `pip install --dry-run` of one package (an install, so
pip reads the `[install]` config section the real install reads), with the interpreter
install.sh uses (`python3`), the same environment, every PIP_* variable and config
file, and never pip's isolated mode. Whatever pip would do in the install, it does
here.

Conservative by construction: UNVERIFIED needs positive evidence that pip never got
an HTTP answer, and nothing else wrong. When unsure: FAIL.

    scripts/pip_index_reachable.py [--timeout SECONDS] [--python EXE] [--package NAME]
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile

REACHABLE, UNREACHABLE, BROKEN = 0, 1, 2

# install.sh builds packages/shared and packages/node with setuptools, fetched from
# the index under build isolation, so any index the install can succeed against has it.
DEFAULT_PACKAGE = "setuptools"

# pip (at -vv) logs every failed index fetch as one line:
#   Could not fetch URL <url>: <reason> - skipping
_FETCH_FAILED = re.compile(r"^Could not fetch URL \S+: (?P<reason>.*) - skipping$", re.M)
# The reasons pip gives when requests raised ConnectionError / ProxyError, i.e. no
# HTTP answer at all. SSL errors are reported under their own reason and are BROKEN.
_NETWORK_REASON = re.compile(r"^(proxy )?connection error: ")
_TLS_WORDS = ("ssl", "certificate", "tls")
# The only ERROR lines an unreachable index produces.
_EXPECTED_ERRORS = (
    "ERROR: Could not find a version that satisfies the requirement",
    "ERROR: No matching distribution found for",
)


def classify(returncode: int, output: str) -> int:
    """REACHABLE, UNREACHABLE or BROKEN for one `pip install --dry-run -vv` exit and output."""
    if returncode == 0:
        return REACHABLE
    if returncode != 1:
        return BROKEN
    reasons = [m.group("reason") for m in _FETCH_FAILED.finditer(output)]
    if not reasons:
        return BROKEN  # no index was even tried: PIP_NO_INDEX, an ignored http host...
    for reason in reasons:
        if not _NETWORK_REASON.match(reason):
            return BROKEN  # the index answered (4xx/5xx) or TLS failed
        if any(word in reason.lower() for word in _TLS_WORDS):
            return BROKEN
    for line in output.splitlines():
        if line.startswith("ERROR:") and not line.startswith(_EXPECTED_ERRORS):
            return BROKEN
    return UNREACHABLE


def probe(python: str, package: str, timeout: float) -> tuple[int, str]:
    """Run `pip install --dry-run` of `package` exactly as the installer's pip would see it."""
    with tempfile.TemporaryDirectory(prefix="pi-index-probe-") as dest:
        command = [
            python,
            "-m",
            "pip",
            "install",
            "--dry-run",
            "--target",
            os.path.join(dest, "target"),
            "--ignore-installed",
            "-vv",
            "--no-deps",
            "--only-binary",
            ":all:",
            "--no-cache-dir",
            "--disable-pip-version-check",
            "--no-input",
            "--retries",
            "0",
            "--timeout",
            str(timeout),
            package,
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout * 6 + 60,
                check=False,
                env=dict(os.environ),
            )
        except OSError as error:
            return BROKEN, f"could not run {python} -m pip: {error}"
        except subprocess.TimeoutExpired:
            return BROKEN, f"{python} -m pip install --dry-run did not finish"
    output = (result.stdout or "") + (result.stderr or "")
    return classify(result.returncode, output), output


def _summary(output: str) -> str:
    fetch = _FETCH_FAILED.search(output)
    if fetch:
        return fetch.group(0)
    errors = [line for line in output.splitlines() if line.startswith("ERROR:")]
    if errors:
        return errors[0]
    lines = output.strip().splitlines()
    return lines[-1] if lines else "(no output)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--python", default="python3", help="the interpreter install.sh uses")
    parser.add_argument("--package", default=DEFAULT_PACKAGE)
    args = parser.parse_args(argv)
    verdict, output = probe(args.python, args.package, args.timeout)
    if verdict == REACHABLE:
        print(f"pip reached its index: fetched {args.package}")
    elif verdict == UNREACHABLE:
        print(f"no package index reachable: {_summary(output)}")
    else:
        print(f"pip index probe failed for a reason that is not the network: {_summary(output)}")
    return verdict


if __name__ == "__main__":
    sys.exit(main())
