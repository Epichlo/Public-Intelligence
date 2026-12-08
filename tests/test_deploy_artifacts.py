"""Deployment artefacts that ship must be able to work on a machine that is not ours.

Audit findings M-36e3520536, M-cf492a77eb (node Dockerfile installed before copying
any source, from a context that cannot see packages/shared), M-71560dea3c,
M-ce50848b3e, M-8356a79931 (systemd unit hardcoded a macOS developer's home and
required an .env at that path). docker-compose.test.yml had already replaced the
Dockerfile with a root-context build; the standalone file was never updated.
"""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOCKERFILE = REPO / "packages" / "node" / "Dockerfile"
UNIT = REPO / "packages" / "node" / "deploy" / "public-intelligence-node.service"


def _lines(path: Path) -> list[str]:
    return [
        ln.strip()
        for ln in path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]


def test_no_deploy_artefact_hardcodes_a_developer_home() -> None:
    for path in (DOCKERFILE, UNIT):
        assert "/Users/" not in path.read_text(encoding="utf-8"), path


def test_dockerfile_copies_shared_and_source_before_installing() -> None:
    lines = _lines(DOCKERFILE)
    install = next(i for i, ln in enumerate(lines) if "pip install" in ln and "shared" in ln)
    copies = [ln for ln in lines[:install] if ln.startswith("COPY")]
    assert any("packages/shared" in ln for ln in copies)
    assert any("packages/node" in ln for ln in copies)


def test_dockerfile_exposes_the_port_the_node_binds() -> None:
    assert "EXPOSE 8080" in _lines(DOCKERFILE)


def test_dockerfile_does_not_run_as_root() -> None:
    assert any(ln.startswith("USER ") and ln != "USER root" for ln in _lines(DOCKERFILE))


def test_unit_environment_file_is_optional() -> None:
    env = [ln for ln in _lines(UNIT) if ln.startswith("EnvironmentFile=")]
    assert env and all(ln.startswith("EnvironmentFile=-") for ln in env)


def test_unit_paths_are_placeholders_to_fill_in() -> None:
    text = UNIT.read_text(encoding="utf-8")
    for key in ("WorkingDirectory", "ExecStart"):
        value = re.search(rf"^{key}=(.*)$", text, re.M)
        assert value and "@PI_DIR@" in value.group(1), key


SCHEDULER_DOCKERFILE = REPO / "packages" / "scheduler" / "Dockerfile"


def test_scheduler_image_healthcheck_probes_readiness() -> None:
    """HEALTHCHECK is what `depends_on: service_healthy` reads (M-9187abab14).

    /health is liveness and answers 200 with no Zenoh listener and a broken store;
    /health/ready is 503 in both cases (docs/OPERATING.md "Health and readiness").
    """
    text = SCHEDULER_DOCKERFILE.read_text(encoding="utf-8")
    probe = [ln for ln in text.splitlines() if "urllib.request" in ln]
    assert probe, "the Scheduler image has no stdlib HEALTHCHECK probe"
    assert all("http://localhost:8000/health/ready'" in ln for ln in probe), probe
    # And through a proxy-free opener (D21): a proxy in the build environment must
    # not route a loopback probe. `urlopen` honours *_PROXY.
    assert all("ProxyHandler({})" in ln and "urlopen(" not in ln for ln in probe), probe


NODE_COMPOSE = REPO / "packages" / "node" / "docker-compose.yml"


def test_the_node_compose_points_ollama_off_the_container() -> None:
    """In a container, the default http://localhost:11434 is the container itself.

    packages/node/docker-compose.yml set no NODE_OLLAMA_HOST, so the node's Ollama
    health was False forever and it served nothing (M-00b868778b). It now defaults
    to the Docker host, the way docker-compose.test.yml does, and maps the name on
    Linux with host-gateway.
    """
    import yaml  # type: ignore[import-untyped]  # no stubs in the venv

    service = yaml.safe_load(NODE_COMPOSE.read_text(encoding="utf-8"))["services"]["node"]
    env = [str(item) for item in service["environment"]]
    assert any(
        item.startswith("NODE_OLLAMA_HOST=") and "host.docker.internal" in item for item in env
    ), env
    assert "host.docker.internal:host-gateway" in service.get("extra_hosts", [])
