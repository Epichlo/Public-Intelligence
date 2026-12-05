#!/usr/bin/env python3
"""Poll `/metrics` and decide whether something is wrong (ROADMAP 4.2, alerting half).

4.2 shipped aggregation and stopped there, with the reason written down: *something
outside the process has to poll and decide, and a half-built alerter would be worse
than none.* This is that something.

**It is a separate process on purpose.** The failure an operator most needs to hear
about is the Scheduler being down, and a background task inside the Scheduler cannot
report that -- it is silent in exactly the case it exists for.

Stdlib only (plus `pi_shared.locality`, itself stdlib-only), no daemon, no config file, no delivery transport. It prints one JSON
object per poll; a cron line or a systemd unit decides what that means.

    SCHEDULER_NETWORK_AUTH_TOKEN=... SCHEDULER_OPERATOR_TOKEN=... \
      scripts/watch_scheduler.py --once --url http://localhost:8000
    scripts/watch_scheduler.py --watch --interval 60 --url ...

The fleet token is read from SCHEDULER_NETWORK_AUTH_TOKEN, or `--token`, which
overrides it but shows in a process listing (M-d36248aee5).

`/metrics` counts requests per node, so it needs the operator's X-Operator-Token as
well as the fleet token (decision D11). It is read from SCHEDULER_OPERATOR_TOKEN, or
`--operator-token`, which overrides it but shows in a process listing. Unset, no
header is sent and the Scheduler's refusal is reported as `unauthorised`.

Only http and https URLs are dialled, and redirects are not followed: urllib copies
every custom header to a redirect's target, cross-origin included, and these headers
are the fleet and operator credentials (M-76e12ccdb3).

Exit codes (`--once`): 0 ok or idle, 1 a rule is firing, 2 unreachable, refused, or
an answer that is not a `/metrics` payload (`malformed`).
"""

import argparse
import http.client
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

try:
    from pi_shared.locality import LocalDirectProxyHandler
except ImportError:  # outside the venv: the module is stdlib-only, so load it in place
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packages/shared/src"))
    from pi_shared.locality import LocalDirectProxyHandler

OK = 0
FIRING = 1
UNREACHABLE = 2

# The three figures the rules read. All are always present in the Scheduler's
# /metrics (scheduler/api/usage.py); one missing means a server this watcher does not
# understand, which must not read as an idle network (M-d99fac7744).
_FIGURES = ("requests_in_window", "nodes_registered", "failure_ratio_in_window")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: the request carries credentials in custom headers."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


# A local Scheduler is never reached through HTTP_PROXY; a remote one still is (D21).
_OPENER = urllib.request.build_opener(_NoRedirect, LocalDirectProxyHandler())


@dataclass(frozen=True)
class Thresholds:
    """Every default here is a guess, which is why they are all arguments.

    Nobody has run this against a real fleet under real load -- there is no fleet
    (D6). Numbers chosen by taste are labelled as such rather than presented as
    tuning.
    """

    failure_ratio: float = 0.25
    # One failure out of one request is a 100% failure ratio and means nothing.
    min_sample: int = 5
    # Consecutive breaches before a ratio rule fires. A single-poll blip that pages
    # someone is the concrete mechanism by which an alerter becomes background noise.
    consecutive: int = 2


@dataclass
class Result:
    state: str
    firing: list[str] = field(default_factory=list)
    breaches: dict[str, int] = field(default_factory=dict)
    detail: dict[str, object] = field(default_factory=dict)


def classify_http_error(status: int) -> str:
    """A rejected credential and a dead server are different problems.

    Collapsing them sends an operator to restart a service that was never down.
    """
    if status in (401, 403):
        return "unauthorised"
    return "unreachable"


def evaluate(
    metrics: dict[str, object],
    thresholds: Thresholds,
    breaches: dict[str, int],
) -> Result:
    """Apply the rules to one `/metrics` payload.

    `breaches` carries the consecutive-breach counters between polls. It is read, not
    mutated: a caller holding the previous Result must be able to compare.
    """
    numbers: list[float] = []
    for name in _FIGURES:
        value = metrics.get(name)
        # bool is an int subclass; True is not a request count. NaN or inf is not a
        # ratio (M-ee30cfb1a5). Breaches are carried, not reset: an unreadable poll
        # is not a recovery, the same rule as an outage.
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
        ):
            return Result(
                state="malformed",
                breaches=dict(breaches),
                detail={"malformed_field": name, "value": repr(value)[:80]},
            )
        numbers.append(float(value))
    requests, nodes, ratio = int(numbers[0]), int(numbers[1]), numbers[2]

    counters = dict(breaches)
    firing: list[str] = []

    # Not debounced. Unlike a ratio this is a binary fact rather than a noisy
    # measurement, and there is no reading of "zero nodes registered" that resolves
    # itself on the next poll without something having changed.
    if nodes == 0:
        firing.append("no_nodes")

    # The sample floor and the debounce both guard this rule, in that order.
    breached = requests >= thresholds.min_sample and ratio >= thresholds.failure_ratio
    counters["high_failure_ratio"] = counters.get("high_failure_ratio", 0) + 1 if breached else 0
    if counters["high_failure_ratio"] >= thresholds.consecutive:
        firing.append("high_failure_ratio")

    # An empty window reports failure_ratio 0.0, because 0/0 is rendered as 0. Calling
    # that `ok` would mean a network that has served nothing reads as flawless -- the
    # same defect the website rules forbid: never render uncertainty as zero. An idle
    # self-hosted network is normal, so `idle` is a state and not an alert.
    if firing:
        state = "alerting"
    elif requests == 0:
        state = "idle"
    else:
        state = "ok"

    return Result(
        state=state,
        firing=firing,
        breaches=counters,
        detail={
            "nodes_registered": nodes,
            "requests_in_window": requests,
            "failure_ratio_in_window": ratio,
            "thresholds": {
                "failure_ratio": thresholds.failure_ratio,
                "min_sample": thresholds.min_sample,
                "consecutive": thresholds.consecutive,
            },
        },
    )


def fetch(
    url: str, token: str, timeout: float, operator_token: str = ""
) -> tuple[dict[str, object] | None, str | None]:
    """Return (metrics, error_state). Exactly one of the two is None."""
    # urlopen also serves file: and ftp:, and a scheme-less URL raised ValueError
    # from Request() before the try below (S310, M-00b0b8c526).
    if urllib.parse.urlsplit(url).scheme.lower() not in ("http", "https"):
        return None, "unreachable"
    headers = {"X-Network-Auth-Token": token}
    if operator_token:
        headers["X-Operator-Token"] = operator_token
    try:
        request = urllib.request.Request(url.rstrip("/") + "/metrics", headers=headers)
        with _OPENER.open(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return None, classify_http_error(exc.code)
    # HTTPException: a truncated or garbled response (IncompleteRead, BadStatusLine)
    # is not an OSError, and it ended the watcher (M-e128d4a5d9).
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError):
        return None, "unreachable"
    # Anything but an object is not a /metrics answer; `evaluate` would crash on
    # `.get` (M-6f2aa74c69).
    if not isinstance(payload, dict):
        return None, "unreachable"
    return payload, None


def poll(
    url: str,
    token: str,
    timeout: float,
    thresholds: Thresholds,
    breaches: dict[str, int],
    operator_token: str = "",
) -> Result:
    metrics, error = fetch(url, token, timeout, operator_token)
    if error is not None or metrics is None:
        # Deliberately does NOT reset the breach counters: an outage in the middle of
        # a degradation is a continuation of it, not a recovery.
        return Result(state=error or "unreachable", breaches=dict(breaches))
    return evaluate(metrics, thresholds, breaches)


def _emit(result: Result, *, once: bool) -> None:
    line: dict[str, object] = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "state": result.state,
        "firing": result.firing,
        **result.detail,
    }
    if once:
        line["note"] = (
            "single poll: no debounce is possible across runs, so a ratio rule "
            "needing consecutive breaches cannot fire here. Use --watch for that."
        )
    print(json.dumps(line), flush=True)


def _exit_code(result: Result) -> int:
    if result.state in ("unreachable", "unauthorised", "malformed"):
        return UNREACHABLE
    return FIRING if result.firing else OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000", help="Scheduler base URL")
    parser.add_argument(
        "--token",
        default=None,
        help="fleet credential (X-Network-Auth-Token); defaults to $SCHEDULER_NETWORK_AUTH_TOKEN",
    )
    parser.add_argument(
        "--operator-token",
        default=None,
        help="operator credential (X-Operator-Token); defaults to $SCHEDULER_OPERATOR_TOKEN",
    )
    parser.add_argument("--once", action="store_true", help="poll once and exit")
    parser.add_argument("--watch", action="store_true", help="poll forever")
    parser.add_argument("--interval", type=float, default=60.0, help="seconds between polls")
    parser.add_argument("--timeout", type=float, default=10.0, help="per-request timeout")
    parser.add_argument("--failure-ratio", type=float, default=Thresholds.failure_ratio)
    parser.add_argument("--min-sample", type=int, default=Thresholds.min_sample)
    parser.add_argument("--consecutive", type=int, default=Thresholds.consecutive)
    args = parser.parse_args(argv)

    thresholds = Thresholds(
        failure_ratio=args.failure_ratio,
        min_sample=args.min_sample,
        consecutive=args.consecutive,
    )

    token = (
        args.token if args.token is not None else os.environ.get("SCHEDULER_NETWORK_AUTH_TOKEN", "")
    )
    operator_token = (
        args.operator_token
        if args.operator_token is not None
        else os.environ.get("SCHEDULER_OPERATOR_TOKEN", "")
    )

    if not args.watch:
        result = poll(args.url, token, args.timeout, thresholds, {}, operator_token)
        _emit(result, once=True)
        return _exit_code(result)

    breaches: dict[str, int] = {}
    while True:
        try:
            result = poll(args.url, token, args.timeout, thresholds, breaches, operator_token)
        except Exception as exc:
            # One bad poll must not end the watcher for good (M-d7300b06a9): that is
            # the silence it exists to prevent. Breaches carry over, as for an outage.
            result = Result(
                state="error", breaches=dict(breaches), detail={"error": type(exc).__name__}
            )
        breaches = result.breaches
        _emit(result, once=False)
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
