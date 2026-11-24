"""The half of ROADMAP 4.2 that decides something is wrong.

`GET /metrics` aggregates. Until now nothing read it, so an operator still learned
that the network had broken by looking at it.

The rule that matters most here is the one about an empty window. `/metrics` reports
`failure_ratio_in_window: 0.0` when it holds no requests at all, because 0/0 is
rendered as 0 -- so the naive threshold check calls a network that has served nothing
"perfectly healthy". Every test below that mentions `idle` exists because of that.

See `specs/something-outside-the-process-notices.md`.
"""

import http.server
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import ClassVar

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
WATCHER = REPO_ROOT / "scripts" / "watch_scheduler.py"

sys.path.insert(0, str(REPO_ROOT / "scripts"))


def _metrics(**overrides: object) -> dict[str, object]:
    """A `/metrics` payload shaped like the real endpoint's."""
    payload: dict[str, object] = {
        "window": "recent",
        "window_size": 200,
        "nodes_registered": 3,
        "requests_in_window": 100,
        "requests_failed_in_window": 1,
        "failure_ratio_in_window": 0.01,
        "prompt_tokens_in_window": 5000,
        "completion_tokens_in_window": 9000,
        "requests_by_node_in_window": {"node-a": 60, "node-b": 40},
    }
    payload.update(overrides)
    return payload


def test_the_watcher_exists() -> None:
    assert WATCHER.exists(), "scripts/watch_scheduler.py is missing"


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------


def test_a_healthy_window_is_ok() -> None:
    from watch_scheduler import Thresholds, evaluate

    result = evaluate(_metrics(), Thresholds(), breaches={})
    assert result.state == "ok", result
    assert not result.firing


def test_an_empty_window_is_idle_not_ok() -> None:
    """0/0 renders as 0.0, which reads as a flawless success rate.

    A network that has served nothing is not healthy and is not broken. Calling it
    `ok` is the specific lie this watcher must not tell; `idle` is a third answer.
    """
    from watch_scheduler import Thresholds, evaluate

    result = evaluate(
        _metrics(requests_in_window=0, requests_failed_in_window=0, failure_ratio_in_window=0.0),
        Thresholds(),
        breaches={},
    )
    assert result.state == "idle", f"an empty window reported {result.state!r}"
    assert not result.firing, "an idle network must not page anyone"


def test_no_registered_nodes_fires() -> None:
    """Nothing can be served. This is true even when the window is empty."""
    from watch_scheduler import Thresholds, evaluate

    result = evaluate(
        # A consistent empty window: no requests, so no failures and no per-node
        # traffic either. The default fixture's 1 failure out of 0 requests let a rule
        # that also needed a failure pass here (M-3fba3bb2f2).
        _metrics(
            nodes_registered=0,
            requests_in_window=0,
            requests_failed_in_window=0,
            failure_ratio_in_window=0.0,
            requests_by_node_in_window={},
        ),
        Thresholds(),
        breaches={},
    )
    assert "no_nodes" in result.firing, result


def test_a_high_failure_ratio_fires_once_debounced() -> None:
    from watch_scheduler import Thresholds, evaluate

    payload = _metrics(requests_failed_in_window=60, failure_ratio_in_window=0.6)
    thresholds = Thresholds(failure_ratio=0.25, min_sample=5, consecutive=2)

    first = evaluate(payload, thresholds, breaches={})
    assert not first.firing, "a single breach must not fire -- that is the flap"
    assert first.breaches["high_failure_ratio"] == 1

    second = evaluate(payload, thresholds, breaches=first.breaches)
    assert "high_failure_ratio" in second.firing, "a sustained breach must fire"


def test_a_recovery_resets_the_breach_counter() -> None:
    """One bad poll then a good one is not an incident."""
    from watch_scheduler import Thresholds, evaluate

    thresholds = Thresholds(failure_ratio=0.25, min_sample=5, consecutive=2)
    bad = evaluate(
        _metrics(requests_failed_in_window=60, failure_ratio_in_window=0.6),
        thresholds,
        breaches={},
    )
    good = evaluate(_metrics(), thresholds, breaches=bad.breaches)

    assert not good.firing
    assert good.breaches.get("high_failure_ratio", 0) == 0, (
        "the counter survived a recovery, so unrelated blips would accumulate into a page"
    )


def test_a_tiny_sample_cannot_fire_the_ratio_rule() -> None:
    """One failure out of one request is a 100% failure ratio and means nothing."""
    from watch_scheduler import Thresholds, evaluate

    thresholds = Thresholds(failure_ratio=0.25, min_sample=5, consecutive=1)
    result = evaluate(
        _metrics(requests_in_window=1, requests_failed_in_window=1, failure_ratio_in_window=1.0),
        thresholds,
        breaches={},
    )
    assert "high_failure_ratio" not in result.firing, result


# ---------------------------------------------------------------------------
# The states an in-process alerter structurally cannot report
# ---------------------------------------------------------------------------


def _run_once(url: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(WATCHER), "--once", "--url", url, "--token", "t"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        check=False,
        # A watcher that never returns fails here instead of hanging the suite
        # (M-d368887589). Its own request timeout is 10 s.
        timeout=60,
    )
    line = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "{}"
    return proc.returncode, json.loads(line)


def test_an_unreachable_scheduler_is_reported_and_exits_two() -> None:
    """The whole reason this is a separate process.

    A thread inside the Scheduler cannot tell you the Scheduler is down. Port 9 is
    the discard port: reliably closed, no network required to prove it.
    """
    code, payload = _run_once("http://127.0.0.1:9")
    assert payload.get("state") == "unreachable", payload
    assert code == 2, f"expected exit 2 for an outage, got {code}"


def test_the_once_output_states_it_cannot_debounce() -> None:
    """A cron-driven single poll has no memory, and must not imply that it does."""
    _code, payload = _run_once("http://127.0.0.1:9")
    assert "note" in payload, payload
    assert "debounce" in str(payload["note"]).lower(), payload


@pytest.mark.parametrize("status_code", [401, 403])
def test_a_rejected_token_is_not_reported_as_an_outage(status_code: int) -> None:
    """A wrong credential and a dead server are different problems.

    Collapsing them sends an operator to restart a service that was never down.
    """
    from watch_scheduler import classify_http_error

    assert classify_http_error(status_code) == "unauthorised"


def test_a_server_error_is_not_reported_as_unauthorised() -> None:
    from watch_scheduler import classify_http_error

    assert classify_http_error(500) == "unreachable"


class _Response:
    """Enough of urlopen's response for `fetch`: a context manager with read()."""

    def __init__(self, body: bytes = b"", raises: BaseException | None = None) -> None:
        self._body = body
        self._raises = raises

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self) -> bytes:
        if self._raises is not None:
            raise self._raises
        return self._body


@pytest.mark.parametrize("body", [b"[]", b'"ok"', b"null", b"3"])
def test_a_non_object_payload_is_unreachable_not_a_crash(
    monkeypatch: pytest.MonkeyPatch, body: bytes
) -> None:
    """M-6f2aa74c69: a list/string/null body reached `metrics.get` and crashed."""
    import watch_scheduler

    monkeypatch.setattr(watch_scheduler._OPENER, "open", lambda *_a, **_k: _Response(body))
    result = watch_scheduler.poll("http://s", "t", 1.0, watch_scheduler.Thresholds(), {})
    assert result.state == "unreachable"


def test_a_truncated_body_is_unreachable_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    """M-e128d4a5d9: IncompleteRead is an HTTPException, not an OSError."""
    import http.client

    import watch_scheduler

    truncated = _Response(raises=http.client.IncompleteRead(b"{", 10))
    monkeypatch.setattr(watch_scheduler._OPENER, "open", lambda *_a, **_k: truncated)
    metrics, error = watch_scheduler.fetch("http://s", "t", 1.0)
    assert (metrics, error) == (None, "unreachable")


# ---------------------------------------------------------------------------
# /metrics is an operator read (decision D11)
# ---------------------------------------------------------------------------


def _capture_requests(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    import watch_scheduler

    sent: list[object] = []

    def fake_urlopen(request: object, *_a: object, **_k: object) -> _Response:
        sent.append(request)
        return _Response(json.dumps(_metrics()).encode())

    monkeypatch.setattr(watch_scheduler._OPENER, "open", fake_urlopen)
    return sent


def test_the_watcher_sends_the_operator_token_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`/metrics` counts requests per node, so it needs X-Operator-Token (D11).

    The environment is the primary source: a flag's value shows in a process listing.
    """
    import watch_scheduler

    sent = _capture_requests(monkeypatch)
    monkeypatch.setenv("SCHEDULER_OPERATOR_TOKEN", "op-from-env")

    assert watch_scheduler.main(["--once", "--url", "http://s", "--token", "t"]) == 0
    assert sent[0].get_header("X-operator-token") == "op-from-env"  # type: ignore[attr-defined]
    assert sent[0].get_header("X-network-auth-token") == "t"  # type: ignore[attr-defined]


def test_the_operator_token_flag_overrides_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import watch_scheduler

    sent = _capture_requests(monkeypatch)
    monkeypatch.setenv("SCHEDULER_OPERATOR_TOKEN", "op-from-env")

    argv = ["--once", "--url", "http://s", "--token", "t", "--operator-token", "op-flag"]
    assert watch_scheduler.main(argv) == 0
    assert sent[0].get_header("X-operator-token") == "op-flag"  # type: ignore[attr-defined]


def test_no_operator_token_is_invented(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unset means no header -- the Scheduler then refuses, and that is `unauthorised`."""
    import watch_scheduler

    sent = _capture_requests(monkeypatch)
    monkeypatch.delenv("SCHEDULER_OPERATOR_TOKEN", raising=False)

    watch_scheduler.main(["--once", "--url", "http://s", "--token", "t"])
    assert sent[0].get_header("X-operator-token") is None  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# What the watcher will dial, and what it sends there
# ---------------------------------------------------------------------------


def test_a_file_url_is_refused_not_read(tmp_path: Path) -> None:
    """T-4b346cd9dc/T-331380033c/T-43d9b11ae6 (S310/B310): urlopen also serves file:.

    A `--url file:///dir` read `dir/metrics` off the local disk and reported it as the
    Scheduler's answer -- an alerter that says `ok` about a file nobody updates.
    """
    import watch_scheduler

    (tmp_path / "metrics").write_text(json.dumps(_metrics()))
    metrics, error = watch_scheduler.fetch(tmp_path.as_uri(), "t", 1.0)
    assert (metrics, error) == (None, "unreachable")


@pytest.mark.parametrize("url", ["scheduler.example.com", "", "ftp://scheduler.example.com"])
def test_a_url_that_is_not_http_is_unreachable_not_a_crash(url: str) -> None:
    """M-00b0b8c526: the Request was built outside the try, so a scheme-less `--url`
    raised ValueError out of `fetch` and ended a `--watch` loop for good."""
    import watch_scheduler

    assert watch_scheduler.fetch(url, "t", 1.0) == (None, "unreachable")


class _Recorder(http.server.BaseHTTPRequestHandler):
    seen: ClassVar[list[dict[str, str]]] = []
    redirect_to: ClassVar[str] = ""

    def do_GET(self) -> None:
        type(self).seen.append(dict(self.headers.items()))
        if type(self).redirect_to:
            self.send_response(302)
            self.send_header("Location", type(self).redirect_to + "/metrics")
            self.end_headers()
            return
        body = json.dumps(_metrics()).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return None


def _serve(handler: type[http.server.BaseHTTPRequestHandler]) -> http.server.HTTPServer:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_a_redirect_does_not_carry_the_credentials_elsewhere() -> None:
    """M-76e12ccdb3: urllib's redirect handler copies every non-content header to the
    new location, cross-origin included -- the fleet AND operator tokens."""
    import watch_scheduler

    class Target(_Recorder):
        seen: ClassVar[list[dict[str, str]]] = []

    class Redirector(_Recorder):
        seen: ClassVar[list[dict[str, str]]] = []

    target = _serve(Target)
    Redirector.redirect_to = f"http://localhost:{target.server_address[1]}"
    redirector = _serve(Redirector)
    try:
        url = f"http://127.0.0.1:{redirector.server_address[1]}"
        metrics, error = watch_scheduler.fetch(url, "fleet-secret", 2.0, "op-secret")
    finally:
        redirector.shutdown()
        target.shutdown()

    assert Redirector.seen, "the watcher never reached the first server"
    leaked = [h for h in Target.seen if "fleet-secret" in h.values() or "op-secret" in h.values()]
    assert not leaked, f"credentials followed the redirect: {leaked}"
    assert (metrics, error) == (None, "unreachable")


def test_the_fleet_token_can_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-d36248aee5: `--token "$TOKEN"` puts the fleet secret in the process listing."""
    import watch_scheduler

    sent = _capture_requests(monkeypatch)
    monkeypatch.setenv("SCHEDULER_NETWORK_AUTH_TOKEN", "fleet-from-env")
    watch_scheduler.main(["--once", "--url", "http://s"])
    assert sent[0].get_header("X-network-auth-token") == "fleet-from-env"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# A payload that is an object but not a /metrics answer
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"requests_in_window": "n/a"}, id="string"),
        pytest.param({"nodes_registered": {"a": 1}}, id="dict"),
        pytest.param({"failure_ratio_in_window": [0.5]}, id="list"),
        pytest.param({"failure_ratio_in_window": float("nan")}, id="nan"),
        pytest.param({"requests_in_window": True}, id="bool"),
    ],
)
def test_a_non_numeric_figure_is_malformed_not_a_crash(overrides: dict[str, object]) -> None:
    """M-ee30cfb1a5 (and mypy T-3716825331/T-0224697bd9/T-0258c1f60e): `int()` and
    `float()` on untyped payload values raised, or took NaN as a ratio."""
    from watch_scheduler import Thresholds, evaluate

    assert evaluate(_metrics(**overrides), Thresholds(), breaches={}).state == "malformed"


@pytest.mark.parametrize(
    "field", ["requests_in_window", "nodes_registered", "failure_ratio_in_window"]
)
def test_a_missing_figure_is_malformed_not_idle(field: str) -> None:
    """M-d99fac7744: a renamed or missing `requests_in_window` defaulted to 0 and read
    as `idle` -- a server the watcher cannot understand reported as quiet."""
    from watch_scheduler import Thresholds, evaluate

    payload = _metrics()
    del payload[field]
    result = evaluate(payload, Thresholds(), breaches={"high_failure_ratio": 1})
    assert result.state == "malformed"
    assert result.breaches == {"high_failure_ratio": 1}, "an unreadable poll is not a recovery"


def test_a_malformed_payload_exits_like_an_unreachable_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import watch_scheduler

    monkeypatch.setattr(
        watch_scheduler._OPENER,
        "open",
        lambda *_a, **_k: _Response(json.dumps(_metrics(requests_in_window="x")).encode()),
    )
    assert watch_scheduler.main(["--once", "--url", "http://s"]) == watch_scheduler.UNREACHABLE


class _StopWatching(BaseException):
    pass


def test_one_failed_poll_does_not_end_the_watch_loop(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """M-d7300b06a9: an unexpected error in one poll ended `--watch` for good."""
    import watch_scheduler

    polls: list[int] = []

    def poll(*_a: object, **_k: object) -> object:
        polls.append(1)
        if len(polls) == 1:
            raise RuntimeError("boom")
        return watch_scheduler.Result(state="ok")

    def sleep(_seconds: float) -> None:
        if len(polls) >= 2:
            raise _StopWatching

    monkeypatch.setattr(watch_scheduler, "poll", poll)
    monkeypatch.setattr("watch_scheduler.time.sleep", sleep)
    with pytest.raises(_StopWatching):
        watch_scheduler.main(["--watch", "--url", "http://s", "--interval", "0"])
    states = [json.loads(line)["state"] for line in capsys.readouterr().out.splitlines()]
    assert states == ["error", "ok"]


def test_the_once_note_is_on_a_successful_poll_too() -> None:
    """The note was only checked on the unreachable path, so a watcher adding it
    only there passed (M-58c4584a55). A healthy single poll cannot debounce either."""

    class Healthy(_Recorder):
        seen: ClassVar[list[dict[str, str]]] = []

    server = _serve(Healthy)
    try:
        code, payload = _run_once(f"http://127.0.0.1:{server.server_address[1]}")
    finally:
        server.shutdown()
    assert payload.get("state") == "ok", payload
    assert code == 0
    assert "debounce" in str(payload.get("note", "")).lower(), payload


@pytest.mark.parametrize("status_code", [401, 403])
def test_a_refused_credential_is_unauthorised_over_http(status_code: int) -> None:
    """classify_http_error was tested alone, so a fetch that mapped every HTTPError
    to `unreachable` passed (M-e2657fd398). This goes through the real HTTP path."""
    import watch_scheduler

    class Refuses(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(status_code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            return None

    server = _serve(Refuses)
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        assert watch_scheduler.fetch(url, "t", 2.0) == (None, "unauthorised")
    finally:
        server.shutdown()
