"""The Scheduler must not hand its responses to any origin that asks (ROADMAP 2.3).

Every assertion here reads the **actual response header**, never the settings
object. The bug being fixed is precisely a config that reads as restrictive and
behaves permissively: `allow_origins=["*"]` with `allow_credentials=True` does not
send `*` — Starlette reflects the caller's own Origin back and sets
`access-control-allow-credentials: true`. Asserting on config would have passed
against that.

See specs/close-the-open-http-surface.md.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scheduler.core.config import Settings
from scheduler.main import create_app

HOSTILE = "https://evil.example"
FRIENDLY = "https://dashboard.public-intelligence.net"


def cors_headers(client: TestClient, origin: str) -> dict[str, str]:
    """Return only the CORS headers a simple cross-origin GET comes back with."""
    response = client.get("/health", headers={"Origin": origin})
    return {k.lower(): v for k, v in response.headers.items() if k.lower().startswith("access-")}


def preflight_headers(client: TestClient, origin: str) -> dict[str, str]:
    """Return the CORS headers a preflight comes back with."""
    response = client.options(
        "/v1/chat/completions",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    return {k.lower(): v for k, v in response.headers.items() if k.lower().startswith("access-")}


def build(origins: list[str] | None = None) -> TestClient:
    """An app whose CORS policy is passed in explicitly.

    Injected rather than read from settings inside `create_app`, for the same reason
    the durable store is (ROADMAP 2.1): middleware is built at app-construction
    time, so a `dependency_overrides` entry would arrive too late to affect it, and
    reading the environment there would let an ambient `.env` change what the suite
    is testing.
    """
    return TestClient(create_app(cors_origins=origins))


# --- closed by default ------------------------------------------------------


def test_no_configured_origin_means_no_cors_headers_at_all() -> None:
    """The default must not let a page read the response.

    Every browser call in packages/website goes to a same-origin Next.js `/api/...`
    route which reaches the services server-side, so nothing legitimate makes a
    cross-origin request. Closed is therefore the correct default, not a trade-off.
    """
    client = build()

    assert cors_headers(client, HOSTILE) == {}


def test_a_hostile_origin_is_never_reflected() -> None:
    """The exact defect: reflecting whatever Origin the caller sent.

    A page could preflight, send `Authorization`, and READ the reply. The request
    would still be sent without these headers -- what they change is whether the
    page gets to see the answer.
    """
    client = build()

    assert "access-control-allow-origin" not in preflight_headers(client, HOSTILE)


def test_credentials_are_not_offered_by_default() -> None:
    """`allow-credentials: true` alongside a reflected origin is the whole bug."""
    client = build()

    assert "access-control-allow-credentials" not in cors_headers(client, HOSTILE)


# --- open only to what an operator named ------------------------------------


def test_a_configured_origin_is_allowed() -> None:
    """Configuring an origin has to actually work, or operators will re-add `*`."""
    client = build([FRIENDLY])

    assert cors_headers(client, FRIENDLY).get("access-control-allow-origin") == FRIENDLY


def test_an_unconfigured_origin_is_still_refused_when_a_list_exists() -> None:
    """An allowlist that allows everything is not an allowlist."""
    client = build([FRIENDLY])

    assert cors_headers(client, HOSTILE).get("access-control-allow-origin") != HOSTILE


def test_the_wildcard_is_never_sent_as_an_origin() -> None:
    """`*` is not a valid answer in any configuration this service supports."""
    for origins in ([], [FRIENDLY]):
        client = build(origins)
        for origin in (HOSTILE, FRIENDLY):
            assert cors_headers(client, origin).get("access-control-allow-origin") != "*"


def test_a_configured_origin_gets_an_explicit_header_allowlist() -> None:
    """`allow_headers=["*"]` accepted any header a page cared to send. Name them.

    Asserted by requesting a header that is NOT on the list and expecting the
    preflight to be refused. Reading `access-control-allow-headers` off an allowed
    preflight cannot tell the two configurations apart: with an explicit list
    Starlette returns the list, and with `*` it echoes whatever was asked for, so
    both come back looking reasonable. Verified by mutation -- an earlier version of
    this test asserted on that header and passed with `allow_headers=["*"]` put back.
    """
    client = build([FRIENDLY])

    allowed = client.options(
        "/v1/chat/completions",
        headers={
            "Origin": FRIENDLY,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    refused = client.options(
        "/v1/chat/completions",
        headers={
            "Origin": FRIENDLY,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-not-on-the-allowlist",
        },
    )

    assert allowed.status_code == 200
    assert refused.status_code == 400, "an unlisted header must not be waved through"


# --- the trap the fix exists to remove --------------------------------------


def test_a_wildcard_origin_is_rejected_at_startup() -> None:
    """An operator setting `SCHEDULER_CORS_ALLOW_ORIGINS=*` must not silently
    reinstate reflected-origin credentials. Failing at boot with a reason beats
    a service that looks configured and answers every origin.
    """
    with pytest.raises(ValueError, match="reflect"):
        Settings(cors_allow_origins=["*"])


def test_the_starlette_behaviour_this_fix_assumes_is_still_true() -> None:
    """Pins the measurement the spec's reasoning rests on.

    Starlette reflects the Origin rather than sending `*` when credentials are
    enabled. If a future Starlette changed that, the spec's argument would be stale
    prose; this fails the suite instead.
    """
    from starlette.applications import Starlette
    from starlette.middleware.cors import CORSMiddleware
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    legacy = Starlette(routes=[Route("/x", lambda r: PlainTextResponse("ok"))])
    legacy.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    response = TestClient(legacy).get("/x", headers={"Origin": HOSTILE})

    assert response.headers["access-control-allow-origin"] == HOSTILE
    assert response.headers["access-control-allow-credentials"] == "true"


def test_create_app_refuses_a_wildcard_too() -> None:
    """`Settings` refuses `*`, but every app in this file is built by injecting
    origins into `create_app`, which took `["*"]` without a word (M-77b73a45b8)."""
    for origins in (["*"], [FRIENDLY, " * "]):
        with pytest.raises(ValueError, match="reflect"):
            create_app(cors_origins=origins)


@pytest.mark.parametrize("bare", ["*", " * ", FRIENDLY])
def test_create_app_refuses_a_bare_string(bare: str) -> None:
    """A string is not a list of origins. `"*"` used to be refused only because
    iterating it yields `"*"`, and any other string went through to Starlette, which
    tests `origin in allow_origins` -- a substring match against one string -- so
    `"https://app.example"` admitted `https://app.ex` too. Refused explicitly, by type."""
    with pytest.raises(TypeError, match="list of origins, not a string"):
        create_app(cors_origins=bare)  # type: ignore[arg-type]


_PROBE = """\
import json, sys
from fastapi.testclient import TestClient
import scheduler.main
response = TestClient(scheduler.main.app).get("/health", headers={"Origin": sys.argv[1]})
print(json.dumps({k.lower(): v for k, v in response.headers.items()}))
"""


def _deployed_headers(tmp_path: Path, origin: str, configured: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SCHEDULER_")}
    env.update(
        SCHEDULER_NETWORK_AUTH_TOKEN="test-auth-token",
        SCHEDULER_CORS_ALLOW_ORIGINS=configured,
        SCHEDULER_DATABASE_PATH=str(tmp_path / "state.db"),
        # Keeps the deployed Settings from reading a host .env, as under pytest.
        PYTEST_CURRENT_TEST="deployed-app-probe",
    )
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE, origin],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    headers: dict[str, str] = json.loads(proc.stdout.strip().splitlines()[-1])
    return headers


def test_the_deployed_app_takes_its_origins_from_settings(tmp_path: Path) -> None:
    """Every other test injects origins into `create_app`. This one imports the
    module-level `app` uvicorn serves, configured only through the environment, so a
    deployed app that dropped `Settings.cors_allow_origins` fails here
    (M-aec0a81b2b)."""
    allowed = _deployed_headers(tmp_path, FRIENDLY, FRIENDLY)
    assert allowed.get("access-control-allow-origin") == FRIENDLY, allowed
    refused = _deployed_headers(tmp_path, HOSTILE, FRIENDLY)
    assert refused.get("access-control-allow-origin") != HOSTILE, refused
