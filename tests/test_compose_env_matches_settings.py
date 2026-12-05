"""Every env var in docker-compose.test.yml must be one the services actually read.

ROADMAP 1.5's specific complaint: the compose file "has never run and its `NODE_ID`
env var is wrong (needs `NODE_NODE_ID`)". A node reading `NODE_ID` silently kept its
default id, so both workers would have collided -- and nothing would have said so,
because a pydantic-settings field simply does not see an env var that does not match
its alias.

**This does not run the compose file.** Docker is not available in every environment
that runs this gate, and pretending otherwise by mocking it away would be worse than
skipping. What it does is close the *class* of defect 1.5 named: a typo'd variable
that is silently ignored. That is checkable statically, cheap, and would have caught
the original bug.

The RUNTIME claim is covered elsewhere now: `.github/workflows/ci.yml::compose-e2e`
brings the stack up on a Docker-capable runner, waits for both workers to register,
refuses an uncredentialed request, and drives one credentialed completion through
gateway -> scheduler -> mesh -> node. Before that job existed, two containers had
never exchanged an inference request anywhere (`docs/PREMISES.md` P2). What this file
still owns is everything that can be judged without a daemon: every variable bound,
the gateway credential present and operator-provided, healthchecks probing with tools
the image actually contains and endpoints something in this stack actually serves,
every container declaring a start command, and image builds whose context can
resolve the local-path `public-intelligence-shared`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from env_binding import accepted_env_names
from pydantic_settings import BaseSettings

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPOSE = REPO_ROOT / "docker-compose.test.yml"

# Env vars consumed by something other than a Settings model.
NOT_SETTINGS_FIELDS = {
    # Read by uvicorn / the container entrypoint rather than by pydantic.
    "PYTHONUNBUFFERED",
    "PATH",
}


def _compose_env() -> dict[str, list[str]]:
    """Environment variable names per service, parsed without a YAML dependency.

    Neither package depends on PyYAML and adding one for a single test would be a
    dependency the shipped services carry for a check. The file's shape is known and
    stable: `- NAME=value` under an `environment:` block.
    """
    text = COMPOSE.read_text(encoding="utf-8")
    services: dict[str, list[str]] = {}
    current: str | None = None
    in_env = False

    for raw in text.splitlines():
        line = raw.rstrip()
        if re.match(r"^  [a-z0-9_-]+:$", line):
            current = line.strip().rstrip(":")
            services.setdefault(current, [])
            in_env = False
        elif re.match(r"^    environment:$", line):
            in_env = True
        elif in_env and re.match(r"^      - [A-Z]", line):
            name = line.strip().lstrip("- ").split("=", 1)[0]
            if current:
                services[current].append(name)
        elif in_env and line and not line.startswith("      "):
            in_env = False
        elif in_env and line.strip() and not line.strip().startswith("#"):
            # Mapping form (`NAME: value`), a quoted entry, anything else: this
            # parser reads only `- NAME=value`, and skipping what it cannot read
            # would let an unread variable through every check (M-22bedadffc).
            pytest.fail(f"unparsed environment entry under {current!r}: {line.strip()!r}")
    return services


@pytest.mark.parametrize(
    ("service_prefix", "import_path"),
    [
        ("node-worker", "node.core.configuration:Settings"),
        ("scheduler", "scheduler.core.config:Settings"),
    ],
)
def test_every_compose_env_var_is_read_by_its_service(
    service_prefix: str, import_path: str
) -> None:
    """A variable the service does not read is a setting that silently does nothing."""
    import importlib

    module_name, class_name = import_path.split(":")
    settings_cls: type[BaseSettings] = getattr(importlib.import_module(module_name), class_name)
    accepted = accepted_env_names(settings_cls)

    unread: dict[str, list[str]] = {}
    matched = {s: n for s, n in _compose_env().items() if s.startswith(service_prefix)}
    # A parser that extracts nothing would leave `unread` empty (M-6b8b2113ad).
    assert matched and all(matched.values()), (
        f"no {service_prefix} service with environment names was parsed: {matched}"
    )
    for service, names in matched.items():
        missed = [n for n in names if n not in accepted and n not in NOT_SETTINGS_FIELDS]
        if missed:
            unread[service] = missed

    assert not unread, (
        f"docker-compose.test.yml sets variables {service_prefix} services do not "
        f"read: {unread}. pydantic-settings ignores an unmatched name silently, so "
        f"the service keeps its default and nothing reports it -- which is exactly "
        f"how NODE_ID sat there instead of NODE_NODE_ID (ROADMAP 1.5)."
    )


def test_the_compose_file_configures_a_gateway_key() -> None:
    """Since ROADMAP C4 an unconfigured gateway refuses every request.

    That is the correct default, and it means this compose file -- which exists so a
    person can send a request through it -- must set a key or it demonstrates
    nothing but 401s.

    Asserted against the LIVE scheduler environment block, not the raw text: the
    first version of this check grepped for "JWT_PUBLIC_KEY" anywhere in the file,
    which a COMMENT mentioning the key satisfies. A check that passes on its own
    documentation is the W9 pattern. The variable must also be an operator-provided
    substitution, not a hardcoded literal: C4's whole point is that no key of
    unknown provenance exists.
    """
    import importlib

    settings_cls: type[BaseSettings] = importlib.import_module("scheduler.core.config").Settings
    accepted = accepted_env_names(settings_cls)

    env = _service_env_block("scheduler")
    assert "SCHEDULER_JWT_PUBLIC_KEY" in env, (
        "docker-compose.test.yml sets no JWT public key on the scheduler service, "
        "so /v1/chat/completions refuses everyone (ROADMAP C4) and the two-node "
        "demo cannot serve a request."
    )
    assert "SCHEDULER_JWT_PUBLIC_KEY" in accepted, (
        "the compose file sets a JWT public key under a name scheduler Settings "
        "does not read -- silently ignored, exactly the NODE_ID class of defect."
    )
    value = env["SCHEDULER_JWT_PUBLIC_KEY"]
    # Exactly the variable, with at most an empty default: `${VAR:-<a PEM>}` starts
    # with `${` too and ships a hardcoded key (M-0057d9250b).
    assert re.fullmatch(r"\$\{SCHEDULER_JWT_PUBLIC_KEY(:?-)?\}", value), (
        f"SCHEDULER_JWT_PUBLIC_KEY is hardcoded in docker-compose.test.yml "
        f"({value!r}). C4 forbids keys of unknown provenance: the public half must "
        f"come from the operator's environment (scripts/mint_token.py mints it)."
    )


def _service_env_block(service: str) -> dict[str, str]:
    """Name -> raw value for ONE service's `environment:` list entries."""
    values: dict[str, str] = {}
    current: str | None = None
    in_env = False
    for raw in COMPOSE.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if re.match(r"^  [a-z0-9_-]+:$", line):
            current = line.strip().rstrip(":")
            in_env = False
        elif re.match(r"^    environment:$", line) and current == service:
            in_env = True
        elif in_env and re.match(r"^      - [A-Z]", line):
            name, _, value = line.strip().lstrip("- ").partition("=")
            values[name] = value
        elif in_env and line and not line.startswith("      "):
            in_env = False
    return values


def test_the_scheduler_healthcheck_needs_nothing_the_image_lacks() -> None:
    """A healthcheck that calls a binary the image does not contain never passes.

    The probe used `curl`, which python:3.12-slim does not ship -- so the Scheduler
    could never report healthy and `depends_on: condition: service_healthy` would
    have kept both nodes waiting forever, on a stack nobody had ever run. Found by
    reading; pinned so it stays found.
    """
    text = COMPOSE.read_text(encoding="utf-8")
    # Inside healthcheck blocks only, comments dropped: a raw-text search let a comment
    # carry the probe, and a `test:`-line-only search missed a list-form `- curl`.
    scheduler_probe = "\n".join(_healthcheck_lines(_service_blocks()["scheduler"]))

    # The stdlib probe the runtime image is guaranteed to serve: it has python.
    # /health/ready, not /health: the nodes wait on this to dial tcp/scheduler:7447,
    # and only readiness is 503 when the Zenoh listener failed to open
    # (M-0d89839013, M-b855b27c8b). /health is 200 whenever the process is up.
    # It opens through a ProxyHandler({}) opener so no proxy in the environment
    # routes a loopback probe (D21; tests/test_loopback_bypasses_proxy.py runs it).
    assert (
        "urllib.request.build_opener(urllib.request.ProxyHandler({}))"
        ".open('http://localhost:8000/health/ready')"
    ) in scheduler_probe, (
        "the scheduler healthcheck no longer probes /health/ready with python's "
        "stdlib through a proxy-free opener; whatever replaced it must exist inside "
        "the runtime image, must fail when the mesh listener is down, and must not "
        "be routed through a proxy."
    )

    probing = [line for line in _healthcheck_lines(text) if re.search(r"\b(curl|wget)\b", line)]
    assert not probing, f"a healthcheck shells out to a tool slim images do not contain: {probing}"


def test_every_service_image_builds_from_a_context_that_has_shared() -> None:
    """`public-intelligence-shared` has no index presence (ROADMAP C8).

    Both package Dockerfiles pip-installed from their own directory as build
    context while hard-depending on that name, so NEITHER image could ever have
    built -- "No matching distribution found", before a single container started.
    The fix lives here rather than in packages/: the build context is the repo root
    and shared is copied in and installed FIRST, the order install.sh and CI
    already knew. Pinned so a later edit cannot quietly shrink the context back to
    something that cannot see packages/shared.
    """
    text = COMPOSE.read_text(encoding="utf-8")

    builds = re.findall(r"context:\s*(\S+)", text)
    assert builds, "docker-compose.test.yml defines no builds"
    for context in builds:
        assert context == ".", (
            f"a service builds from context {context!r}; only the repo root can see "
            f"packages/shared, which every image must install to resolve "
            f"public-intelligence-shared"
        )

    # A real instruction line, not a comment that mentions one (M-ac8d8ab950).
    assert re.search(r"^\s*COPY packages/shared ", text, re.MULTILINE), (
        "no build copies packages/shared into its context staging, so pip resolves "
        "public-intelligence-shared from the index and fails"
    )


def _healthcheck_lines(text: str) -> list[str]:
    """Non-comment lines inside every `healthcheck:` block of `text`, stripped."""
    found: list[str] = []
    indent: int | None = None
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        depth = len(raw) - len(raw.lstrip())
        if indent is not None and depth <= indent:
            indent = None
        if indent is not None:
            found.append(stripped.split(" #", 1)[0])
        elif re.match(r"^\s*healthcheck:\s*$", raw):
            indent = depth
    return found


def _service_blocks() -> dict[str, str]:
    """Every service's raw YAML block, keyed by name -- no YAML dependency.

    Scoped to the `services:` section: `networks:` also holds two-space-indented
    keys, and the top-level `x-service-build` anchor is not a service either.
    """
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    in_services = False
    for raw in COMPOSE.read_text(encoding="utf-8").splitlines():
        if re.match(r"^services:$", raw):
            in_services = True
            continue
        if in_services and raw and not raw[0].isspace():
            in_services = False  # the next top-level key ends the section
        if not in_services:
            continue
        found = re.match(r"^  ([a-z0-9_-]+):\s*$", raw)
        if found:
            current = found.group(1)
            blocks[current] = []
        elif current:
            blocks[current].append(raw)
    return {name: "\n".join(body) for name, body in blocks.items()}


def test_every_compose_service_declares_a_start_command() -> None:
    """A container with no start command serves nothing, ever.

    The shared build template once ended at WORKDIR with no CMD, so both service
    containers inherited the base image's default -- an interactive python3 on
    stdin -- and exited the instant they started. Nothing crashed: the healthcheck
    just never passed, `depends_on: condition: service_healthy` never resolved, and
    the E2E job would have timed out on every run. Found by audit AFTER the stack
    was committed as runnable, which is exactly when a static pin earns its keep.
    """
    blocks = _service_blocks()
    expected = {"scheduler", "node-worker-1", "node-worker-2", "ollama-spoof"}
    missing = expected - set(blocks)
    assert not missing, f"docker-compose.test.yml lost services: {sorted(missing)}"

    commandless = []
    for name in sorted(expected):
        block = blocks[name]
        # Either compose-level `command:` or a CMD baked into that service's own
        # inline Dockerfile (the stand-in bakes its CMD; the three services declare).
        has_compose_command = re.search(r"^    command:", block, flags=re.MULTILINE)
        has_dockerfile_cmd = re.search(r"^\s+CMD\b", block, flags=re.MULTILINE)
        if not (has_compose_command or has_dockerfile_cmd):
            commandless.append(name)

    assert not commandless, (
        f"{commandless} declare no start command, so they inherit the base image "
        f"default (interactive python3 on stdin), exit at once, and nothing "
        f"downstream can ever go healthy."
    )


def test_each_service_serves_what_its_healthcheck_probes() -> None:
    """The probe must point at something this stack actually runs.

    The scheduler's healthcheck polls /health on :8000, so its start command must be
    the uvicorn serving scheduler.main on :8000 -- not merely SOME long-running
    process, which would go healthy while serving nothing. The workers have no
    healthcheck; their registration IS their liveness proof, so what is pinned here
    is only that they still run the node entrypoint rather than anything else that
    merely stays up.
    """
    blocks = _service_blocks()

    scheduler_command = re.search(r"^    command:\s*(.+)$", blocks["scheduler"], flags=re.MULTILINE)
    assert scheduler_command, "scheduler declares no start command"
    joined = " ".join(re.findall(r'"([^"]+)"', scheduler_command.group(1)))
    assert "uvicorn" in joined and "scheduler.main:app" in joined, (
        f"the scheduler does not start its FastAPI app: {joined!r}"
    )
    # `--port 8000` as one argument pair: separate substring checks passed `--port 18000`.
    assert re.search(r"--port[ =]8000(?!\d)", joined), (
        f"the scheduler does not serve :8000, which is the port its healthcheck probes: {joined!r}"
    )

    for worker in ("node-worker-1", "node-worker-2"):
        worker_command = re.search(r"^    command:\s*(.+)$", blocks[worker], flags=re.MULTILINE)
        assert worker_command, f"{worker} declares no start command"
        worker_joined = " ".join(re.findall(r'"([^"]+)"', worker_command.group(1)))
        assert worker_joined.strip() == "python -m node.main", (
            f"{worker} does not run the node entrypoint: {worker_joined!r}"
        )


def test_the_two_workers_do_not_share_a_credential() -> None:
    """Decision D9, checked in the only file that runs two nodes at once.

    Both workers carried `NODE_NETWORK_AUTH_TOKEN=local-dev-token` -- the same value
    as each other and as the Scheduler's fleet token. ROADMAP 2.7 keys every
    state-changing mesh message on the node's own credential so that one host cannot
    forge messages as another; with one shared value that property is not merely
    untested here, it is false, and this is the file a person runs to see two nodes
    work.

    The admission token is expected to be shared -- that is what a fleet secret is.
    The per-node one is not.
    """
    values: dict[str, dict[str, str]] = {}
    current: str | None = None
    in_env = False
    for raw in COMPOSE.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if re.match(r"^  [a-z0-9_-]+:$", line):
            current = line.strip().rstrip(":")
            values.setdefault(current, {})
            in_env = False
        elif re.match(r"^    environment:$", line):
            in_env = True
        elif in_env and re.match(r"^      - [A-Z]", line) and current:
            name, _, value = line.strip().lstrip("- ").partition("=")
            values[current][name] = value
        elif in_env and line and not line.startswith("      "):
            in_env = False

    workers = {name: env for name, env in values.items() if name.startswith("node-worker")}
    assert len(workers) >= 2, "expected docker-compose.test.yml to define two workers"

    # Judged by WHERE each value comes from, not by the raw text (M-8ca4aa7f5a): the
    # text `${A:-shared}` differs from `${B:-shared}` and both resolve to `shared`, and
    # two different variables can hold one value. So each credential must be its own
    # REQUIRED variable -- `:?`, no default for compose to fall back to -- and CI must
    # mint each from its own random draw (test_ci_mints_every_compose_secret_per_run).
    credentials = {name: env.get("NODE_NETWORK_AUTH_TOKEN") for name, env in workers.items()}
    variables = {name: _required_variable(value) for name, value in credentials.items()}
    assert all(variables.values()), (
        f"a worker's NODE_NETWORK_AUTH_TOKEN is not a required ${{VAR:?...}} with no "
        f"default -- a literal in this public file, a default, or missing: {credentials}"
    )
    assert len(set(variables.values())) == len(variables), (
        f"two workers read one variable for NODE_NETWORK_AUTH_TOKEN, so either can seal "
        f"mesh envelopes as the other and ROADMAP 2.7's per-node isolation is false in "
        f"the demo itself (decision D9): {variables}"
    )

    fleet = _required_variable(values.get("scheduler", {}).get("SCHEDULER_NETWORK_AUTH_TOKEN"))
    assert fleet, "the scheduler's SCHEDULER_NETWORK_AUTH_TOKEN was not parsed as a variable"
    for name, variable in variables.items():
        assert variable != fleet, (
            f"{name}'s own credential IS the fleet's admission secret, which every "
            f"host on the fleet holds -- the exact conflation D9 separates"
        )


def _required_variable(value: str | None) -> str | None:
    """`VAR` for a value that is exactly `${VAR:?message}`, else None."""
    match = re.fullmatch(r"\$\{([A-Z_][A-Z0-9_]*):\?[^}]*\}", value or "")
    return match.group(1) if match else None


def _compose_secret_variables() -> set[str]:
    code = "\n".join(
        ln
        for ln in COMPOSE.read_text(encoding="utf-8").splitlines()
        if not ln.lstrip().startswith("#")
    )
    return set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*):\?", code))


def test_ci_mints_every_compose_secret_per_run() -> None:
    """Every required variable the stack reads is a fresh random value in CI.

    Distinct variables only mean distinct credentials if nothing sets two of them to
    one value, so each must be written to $GITHUB_ENV from its own `openssl rand`.
    SCHEDULER_JWT_PUBLIC_KEY is the exception: it is a public key, read from the
    keypair the job generates.
    """
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    secrets = _compose_secret_variables() - {"SCHEDULER_JWT_PUBLIC_KEY"}
    assert {"PI_FLEET_TOKEN", "PI_WORKER_1_TOKEN", "PI_WORKER_2_TOKEN"} <= secrets, secrets
    drawn: dict[str, str] = {}
    for variable in sorted(secrets):
        exported = re.search(rf'echo "{variable}=\$(\w+)" >> "\$GITHUB_ENV"', workflow)
        assert exported, f"CI never sets {variable}, so compose-e2e cannot start"
        shell_var = exported.group(1)
        assert re.search(rf'^\s*{shell_var}="\$\(openssl rand -hex 16\)"$', workflow, re.M), (
            f"{variable} is not drawn from openssl rand in CI"
        )
        assert re.search(rf'::add-mask::\${shell_var}"', workflow), f"{variable} is not masked"
        drawn[variable] = shell_var
    assert len(set(drawn.values())) == len(drawn), f"two secrets share one draw: {drawn}"


def test_the_compose_file_does_not_reference_removed_settings() -> None:
    """A comment describing a setting that no longer exists is a trap for a reader.

    `TELEMETRY_SECRET_KEY` was removed by ROADMAP 2.7 -- mesh envelopes are keyed on
    each node's own credential now. A file telling an operator both services must
    agree on it describes a system that has not existed for several commits.
    """
    # Comments are stripped. A comment saying "TELEMETRY_SECRET_KEY no longer
    # exists" is the correct thing to have; only a live setting is the trap. This
    # test failed on its own explanation the first time it ran, which is the fourth
    # instance of that pattern in this change set and the reason it is worth naming.
    config = "\n".join(
        line
        for line in COMPOSE.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    for removed in ("TELEMETRY_SECRET_KEY", "hosted_models", "HOSTED_MODELS"):
        assert removed not in config, (
            f"docker-compose.test.yml still SETS {removed}, which no longer exists. "
            f"(Mentioning it in a comment is fine and expected.)"
        )


def test_the_fleet_token_is_not_in_the_compose_file_and_ports_stay_local() -> None:
    """M-666fd38c40: the fleet admission token was the literal `local-dev-token`, and
    the Scheduler published 8000/7447 on every host interface. Anyone who could reach
    the host and read this public file could register a node into the demo fleet.

    The token now comes from PI_FLEET_TOKEN (compose refuses to start without it), and
    every published port is bound to loopback; containers reach each other over the
    compose network, which publishing does not affect.
    """
    text = COMPOSE.read_text(encoding="utf-8")
    code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    for name in ("SCHEDULER_NETWORK_AUTH_TOKEN", "NODE_FLEET_TOKEN"):
        values = [ln.split("=", 1)[1] for ln in code if ln.strip().startswith(f"- {name}=")]
        assert values, f"{name} is not set in docker-compose.test.yml"
        assert all(v.startswith("${PI_FLEET_TOKEN:?") for v in values), (
            f"{name} is not taken from a required PI_FLEET_TOKEN: {values}"
        )
    published = re.findall(r'^\s+- "([^"]+:\d+)"$', "\n".join(code), flags=re.M)
    assert published, "found no published ports to check"
    assert all(p.startswith("127.0.0.1:") for p in published), (
        f"a port is published on every interface: {published}"
    )
