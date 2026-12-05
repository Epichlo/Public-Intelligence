"""`docs/QUICKSTART.md` names only things that exist.

A quickstart rots silently: a flag is renamed, a route moves, and the document keeps
telling people to type the old one. This checks each script, flag, route, setting
and response field it names against the code. See specs/quickstart.md.

It checks names, not prose. The commands are run by scripts/verify_walkthrough.py
and scripts/verify_install.sh.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
QUICKSTART = (REPO_ROOT / "docs" / "QUICKSTART.md").read_text(encoding="utf-8")


def _source(*parts: str) -> str:
    return (REPO_ROOT.joinpath(*parts)).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "path",
    sorted(
        set(re.findall(r"(?:scripts|docs|packages)/[A-Za-z0-9_./-]+\.(?:py|sh|md)", QUICKSTART))
    ),
)
def test_every_file_it_names_exists(path: str) -> None:
    assert (REPO_ROOT / path).is_file(), f"QUICKSTART.md names {path}, which does not exist"


@pytest.mark.parametrize("link", sorted(set(re.findall(r"\]\((?!http)([^)#]+)\)", QUICKSTART))))
def test_every_relative_link_resolves(link: str) -> None:
    assert (REPO_ROOT / "docs" / link).resolve().exists(), f"broken link: {link}"


@pytest.mark.parametrize(
    ("flag", "script"),
    [
        ("--scheduler-url", "install.sh"),
        ("--bootstrap-router", "install.sh"),
        ("--start", "install.sh"),
        ("--tenant", "scripts/mint_token.py"),
        ("--hours", "scripts/mint_token.py"),
        ("--issue", "scripts/mint_invite.py"),
        ("--ollama-url", "scripts/verify_walkthrough.py"),
        ("--model", "scripts/verify_walkthrough.py"),
    ],
)
def test_every_flag_it_uses_is_accepted(flag: str, script: str) -> None:
    assert flag in QUICKSTART, f"{flag} left the quickstart; drop it from this list"
    assert flag in _source(script), f"{script} does not accept {flag}"


@pytest.mark.parametrize("variable", ["NETWORK_AUTH_TOKEN", "INVITE_CODE"])
def test_the_installer_reads_the_environment_names_it_is_told_to_export(variable: str) -> None:
    assert f"export {variable}" in QUICKSTART
    assert f"${{{variable}:-}}" in _source("install.sh")


@pytest.mark.parametrize(
    ("method", "route", "service"),
    [
        ("post", "/v1/credentials", "scheduler"),
        ("get", "/nodes", "scheduler"),
        ("get", "/health", "scheduler"),
        ("get", "/v1/models", "scheduler"),
        ("post", "/v1/chat/completions", "scheduler"),
        ("get", "/health/ready", "node"),
        ("get", "/api/v1/node/contribution", "node"),
    ],
)
def test_every_route_it_calls_is_served(method: str, route: str, service: str) -> None:
    """Against each app's own route table, not a grep of its source."""
    if service == "scheduler":
        from scheduler.main import create_app

        paths = create_app().openapi()["paths"]
    else:
        from node.main import app

        paths = app.openapi()["paths"]

    # The two the OpenAI client reaches through `base_url=".../v1"` are not spelled
    # out as paths in the document; the snippet's method names are checked instead.
    spelled = {"/v1/models": "client.models.list()", "/v1/chat/completions": "chat.completions"}
    assert spelled.get(route, route) in QUICKSTART
    assert method in paths.get(route, {}), f"{service} does not serve {method.upper()} {route}"


@pytest.mark.parametrize(
    "field",
    ["scheduler_registered", "wan_connected", "registration_error", "registration_hint"],
)
def test_every_readiness_field_it_explains_is_returned(field: str) -> None:
    assert field in QUICKSTART
    assert f'"{field}"' in _source("packages", "node", "src", "node", "api", "inference.py")


@pytest.mark.parametrize(
    "kind", ["Scheduler HTTP 401", "Scheduler HTTP 403", "Scheduler unreachable"]
)
def test_every_failure_kind_it_explains_is_one_the_node_reports(kind: str) -> None:
    from node.api.inference import registration_problem

    status = kind.rsplit(" ", 1)[-1]
    error = f"failed with status {status}: x" if status.isdigit() else "connection refused"

    assert kind in QUICKSTART
    problem = registration_problem(error)
    assert problem is not None
    assert problem["kind"] == kind


def test_the_settings_it_names_are_the_ones_the_setup_script_writes() -> None:
    setup = _source("scripts", "setup_coordinator.py")

    for name in ("SCHEDULER_NETWORK_AUTH_TOKEN",):
        assert name in QUICKSTART
        assert f'"{name}"' in setup


def test_it_says_what_was_not_run() -> None:
    for phrase in ("UNVERIFIED", "not redeemable", "no revocation"):
        assert phrase.lower() in QUICKSTART.lower()


@pytest.mark.parametrize("doc", ["docs/QUICKSTART.md", "packages/website/README.md"])
def test_it_warns_that_a_same_host_reverse_proxy_makes_every_visitor_loopback(doc: str) -> None:
    """D18's one unenforced caveat, where an operator deploying the dashboard reads.

    A proxy on the dashboard's own machine connects from 127.0.0.1, so server.mjs's
    socket check sees every visitor as local. Only D18 used to say so.
    """
    text = " ".join(_source(*doc.split("/")).split())

    assert re.search(r"same[- ](?:machine|host) reverse proxy", text, re.I), (
        f"{doc} does not warn about a same-host reverse proxy"
    )
    assert re.search(r"reverse proxy.{0,400}DASHBOARD_ALLOW_REMOTE=1", text, re.I), (
        f"{doc} must say what to do behind one: keep DASHBOARD_ALLOW_REMOTE=1 set"
    )
