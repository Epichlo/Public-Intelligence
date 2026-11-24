"""The Node must not hand its responses to any origin that asks (ROADMAP 2.3).

Same defect as the Scheduler's, and it matters more here: a Node runs on a host's
own machine, usually on localhost, so a reflected-origin policy makes it readable
from any page that host visits in a browser.

See specs/close-the-open-http-surface.md.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from node.core.configuration import Settings
from node.main import create_app

HOSTILE = "https://evil.example"
FRIENDLY = "http://localhost:3000"


def cors_headers(client: TestClient, origin: str) -> dict[str, str]:
    """Return only the CORS headers a simple cross-origin GET comes back with."""
    response = client.get("/health", headers={"Origin": origin})
    return {k.lower(): v for k, v in response.headers.items() if k.lower().startswith("access-")}


def build(origins: list[str] | None = None) -> TestClient:
    """A node app whose CORS policy is passed in explicitly.

    `raise_server_exceptions=False` and no `with` block: the lifespan starts the
    whole Runtime, which is not what this file is testing.
    """
    return TestClient(create_app(cors_origins=origins))


def test_no_configured_origin_means_no_cors_headers_at_all() -> None:
    """Closed by default. The dashboard reaches this through a server-side proxy."""
    assert cors_headers(build(), HOSTILE) == {}


def test_a_hostile_origin_is_never_reflected() -> None:
    """`allow_origins=["*"]` with credentials reflects the caller's Origin back."""
    assert cors_headers(build(), HOSTILE).get("access-control-allow-origin") != HOSTILE


def test_credentials_are_not_offered_by_default() -> None:
    """No `allow-credentials: true` unless an operator named the origins."""
    assert "access-control-allow-credentials" not in cors_headers(build(), HOSTILE)


def test_a_configured_origin_is_allowed() -> None:
    """A host running their own browser UI on localhost can opt in."""
    assert cors_headers(build([FRIENDLY]), FRIENDLY).get("access-control-allow-origin") == FRIENDLY


def test_an_unconfigured_origin_is_still_refused_when_a_list_exists() -> None:
    """Opting one origin in must not open the door to all of them."""
    assert cors_headers(build([FRIENDLY]), HOSTILE).get("access-control-allow-origin") != HOSTILE


def test_the_wildcard_is_never_sent_as_an_origin() -> None:
    """`*` is not a valid answer in any configuration this service supports."""
    for origins in ([], [FRIENDLY]):
        for origin in (HOSTILE, FRIENDLY):
            assert cors_headers(build(origins), origin).get("access-control-allow-origin") != "*"


def test_a_wildcard_origin_is_rejected_at_startup() -> None:
    """`NODE_CORS_ALLOW_ORIGINS=*` must not silently reinstate the defect."""
    with pytest.raises(ValueError, match="reflect"):
        Settings(cors_allow_origins=["*"])


def preflight_headers(client: TestClient, origin: str) -> dict[str, str]:
    """Return the CORS headers a preflight for a credentialed POST comes back with."""
    response = client.options(
        "/infer",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-network-auth-token",
        },
    )
    return {k.lower(): v for k, v in response.headers.items() if k.lower().startswith("access-")}


def test_a_hostile_preflight_is_not_answered_with_its_origin() -> None:
    """A browser sends a preflight before any credentialed POST. Reflection there is
    what lets a page drive the control API, so it is checked on its own
    (M-038dde11bb)."""
    for origins in (None, [FRIENDLY]):
        headers = preflight_headers(build(origins), HOSTILE)
        assert headers.get("access-control-allow-origin") not in (HOSTILE, "*"), headers


def test_a_configured_origin_gets_its_preflight_answered() -> None:
    """The positive control: without it the test above passes for an app with no
    preflight handling at all."""
    headers = preflight_headers(build([FRIENDLY]), FRIENDLY)
    assert headers.get("access-control-allow-origin") == FRIENDLY, headers
    assert "x-network-auth-token" in headers.get("access-control-allow-headers", "").lower()


def test_create_app_refuses_a_wildcard_too() -> None:
    """`Settings` refuses `*`, but `create_app` is the function that installs the
    middleware, and it took `["*"]` without a word -- reinstating reflected-origin
    credentials for any caller that builds the app directly (M-72d4c320da)."""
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


def test_the_wildcard_is_refused_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The docstring above names `NODE_CORS_ALLOW_ORIGINS=*`; the keyword argument is
    not the path an operator takes (M-92a847f699)."""
    monkeypatch.setenv("NODE_NETWORK_AUTH_TOKEN", "t" * 64)
    for value in ("*", '["*"]', f"{FRIENDLY},*"):
        monkeypatch.setenv("NODE_CORS_ALLOW_ORIGINS", value)
        with pytest.raises(ValueError, match="reflect"):
            Settings()


_PROBE = """\
import json, sys
from fastapi.testclient import TestClient
import node.main
response = TestClient(node.main.app).get("/health", headers={"Origin": sys.argv[1]})
print(json.dumps({k.lower(): v for k, v in response.headers.items()}))
"""


def _deployed_headers(tmp_path: Path, origin: str, configured: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "NETWORK_AUTH"))}
    env.update(
        NODE_NETWORK_AUTH_TOKEN="t" * 64,
        NODE_CORS_ALLOW_ORIGINS=configured,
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
    deployed app that ignored `NODE_CORS_ALLOW_ORIGINS` fails here (M-91fe9f7cd2)."""
    allowed = _deployed_headers(tmp_path, FRIENDLY, FRIENDLY)
    assert allowed.get("access-control-allow-origin") == FRIENDLY, allowed
    refused = _deployed_headers(tmp_path, HOSTILE, FRIENDLY)
    assert refused.get("access-control-allow-origin") != HOSTILE, refused
