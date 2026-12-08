"""Installer re-runs change what was asked, keep what was not, and never hang.

install.sh is run for real in a copy of the tree. install.ps1 is checked statically,
because there is no PowerShell here.

- M-85850dead9: `--scheduler-url` given last failed on `shift 2`, and
  `--scheduler-url --force` swallowed `--force` as the URL.
- M-ca010adc67 / M-72e8bfbaf4: `nvidia-smi` and `docker info` ran with no timeout.
- M-0ca81790ba: on a re-run, --invite-code and --bootstrap-router were ignored.
- M-85e357fd15 (and the install.sh twin): a re-run without --scheduler-url reset
  NODE_SCHEDULER_URL to the default.
- M-d8fd4611b6 / M-97b3c7fda7: the dry-run described a fresh install, including a
  dashboard token promise, when the real run would keep both existing files.
- M-c4c0520062: the upgrade path gave the node a new credential and left the
  dashboard's .env.local holding the old one.
- M-038d4495a1 / M-d2ee53a536 (install.ps1): any Python 3.x passed the candidate
  check, and a zip checkout's re-run deleted packages/node/.env.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from posix_shell import bash

REPO_ROOT = Path(__file__).resolve().parent.parent
posix = pytest.mark.skipif(sys.platform == "win32", reason="install.sh is bash")


def _tree(tmp_path: Path) -> Path:
    work = tmp_path / "repo"
    shutil.copytree(
        REPO_ROOT,
        work,
        ignore=shutil.ignore_patterns(
            ".git", ".venv", "node_modules", "__pycache__", "*.db", ".next", ".env", ".env.local"
        ),
        symlinks=True,
    )
    return work


def _install(
    work: Path, *args: str, env: dict[str, str] | None = None, timeout: int = 300
) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if k not in ("SCHEDULER_URL", "INVITE_CODE")}
    return subprocess.run(
        [bash(), str(work / "install.sh"), "--skip-venv", "--skip-docker", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=work,
        env={**base, **(env or {})},
        check=False,
    )


def _value(path: Path, key: str) -> str | None:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    return None


@posix
@pytest.mark.parametrize("args", [["--scheduler-url"], ["--scheduler-url", "--force"]])
def test_a_value_flag_without_its_value_is_refused(tmp_path: Path, args: list[str]) -> None:
    work = _tree(tmp_path)
    result = _install(work, "--dry-run", *args)
    assert result.returncode == 2, result.stdout[-2000:] + result.stderr[-2000:]
    assert "needs a value" in result.stdout + result.stderr


@posix
def test_hung_probes_do_not_hang_the_installer(tmp_path: Path) -> None:
    work = _tree(tmp_path)
    fake = tmp_path / "bin"
    fake.mkdir()
    for name in ("nvidia-smi", "docker"):
        tool = fake / name
        tool.write_text("#!/bin/sh\nexec sleep 60\n", encoding="utf-8")
        tool.chmod(0o755)
    env = {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "PI_PROBE_TIMEOUT_SECONDS": "2"}
    started = time.monotonic()
    result = subprocess.run(
        [bash(), str(work / "install.sh"), "--dry-run", "--skip-venv"],
        capture_output=True,
        text=True,
        timeout=40,
        cwd=work,
        env={**os.environ, **env},
        check=False,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    assert time.monotonic() - started < 30


@posix
def test_a_rerun_writes_what_it_was_given_and_keeps_the_url(tmp_path: Path) -> None:
    work = _tree(tmp_path)
    env_file = work / "packages/node/.env"
    first = _install(work, "--scheduler-url", "https://sched.example.org")
    assert first.returncode == 0, first.stdout[-2000:] + first.stderr[-2000:]

    again = _install(
        work, "--invite-code", "inv-123", "--bootstrap-router", "tcp/router.example.org:7447"
    )
    assert again.returncode == 0, again.stdout[-2000:] + again.stderr[-2000:]
    assert _value(env_file, "NODE_SCHEDULER_URL") == "https://sched.example.org"
    assert _value(env_file, "NODE_INVITE_CODE") == "inv-123"
    assert _value(env_file, "NODE_BOOTSTRAP_ROUTERS") == '["tcp/router.example.org:7447"]'

    chosen = _install(work, "--scheduler-url", "https://other.example.org")
    assert chosen.returncode == 0
    assert _value(env_file, "NODE_SCHEDULER_URL") == "https://other.example.org"


@posix
def test_the_dry_run_on_an_existing_install_describes_the_upgrade(tmp_path: Path) -> None:
    work = _tree(tmp_path)
    assert _install(work).returncode == 0
    result = _install(work, "--dry-run")
    assert result.returncode == 0
    out = result.stdout
    assert "Would keep" in out and "keep its NODE_SCHEDULER_URL" in out
    assert "NODE_ID=" not in out, "printed a fresh file the real run would not write"
    assert "Would leave" in out
    assert "the same token written to packages/node/.env" not in out


@posix
def test_a_new_node_credential_reaches_an_existing_dashboard_env(tmp_path: Path) -> None:
    work = _tree(tmp_path)
    env_file = work / "packages/node/.env"
    web_env = work / "packages/website/.env.local"
    assert _install(work).returncode == 0
    # A legacy install: no node credential yet, and a dashboard env holding a stale one.
    env_file.write_text(
        "\n".join(
            line
            for line in env_file.read_text().splitlines()
            if not line.startswith("NODE_NETWORK_AUTH_TOKEN=")
        )
        + "\n"
    )
    web_env.write_text("SCHEDULER_URL=http://localhost:8000\nNODE_AUTH_TOKEN=stale\n")
    result = _install(work)
    assert result.returncode == 0, result.stdout[-2000:]
    node_token = _value(env_file, "NODE_NETWORK_AUTH_TOKEN")
    assert node_token and node_token != "stale"
    assert _value(web_env, "NODE_AUTH_TOKEN") == node_token


PS1 = (REPO_ROOT / "install.ps1").read_text(encoding="utf-8")


def test_windows_python_candidates_must_meet_the_package_floor() -> None:
    body = PS1[PS1.index("function Test-PythonCandidate") :]
    body = body[: body.index("\n}\n")]
    assert '-like "Python 3*"' not in body
    assert re.search(r"-match\s+'\^Python 3\\\.\(\\d\+\)'", body), body
    assert "-ge 11" in body  # requires-python >=3.11; was -ge 10 (M-2b652be0c2)


def test_windows_redownload_keeps_the_node_env() -> None:
    start = PS1.index("Downloading Public Intelligence from GitHub")
    block = PS1[start : PS1.index("$RepoRoot = $WorkDir", start)]
    save = block.index("Copy-Item -Path $OldEnv")
    remove = block.index("Remove-Item -Path $WorkDir")
    restore = block.index('Join-Path $WorkDir "packages/node/.env") -Force')
    assert save < remove < restore


def test_windows_rerun_keeps_the_url_unless_one_was_given() -> None:
    upgrade = PS1[PS1.index("} else {\n", PS1.index("WriteAllText($EnvFile")) :]
    upgrade = upgrade[: upgrade.index("NODE_NETWORK_AUTH_TOKEN")]
    assert "$PSBoundParameters.ContainsKey('SchedulerUrl')" in upgrade
    assert upgrade.index("ContainsKey('SchedulerUrl')") < upgrade.index("Set-EnvLine")


# What installers before D6 wrote as defaults: a Scheduler that does not answer and a
# bootstrap router on a domain that was never registered.
DEAD_SCHEDULER_URL = "https://scheduler-publicintelligence.onrender.com"
DEAD_ROUTERS = '["tcp/bootstrap.public-intelligence.net:7447"]'


def _plant(env_file: Path, **values: str) -> None:
    lines = env_file.read_text(encoding="utf-8").splitlines()
    for key, value in values.items():
        lines = [f"{key}={value}" if ln.startswith(f"{key}=") else ln for ln in lines]
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


@posix
def test_a_rerun_replaces_a_known_dead_default_and_says_so(tmp_path: Path) -> None:
    """An old .env naming the unregistered domain must not survive a re-install.

    The re-run keeps an existing URL and router list (M-85e357fd15), which kept the
    pre-D6 defaults forever on every host installed before D6. A value this project
    itself shipped and knows is dead is replaced by today's default, loudly.
    """
    work = _tree(tmp_path)
    env_file = work / "packages/node/.env"
    assert _install(work).returncode == 0
    _plant(env_file, NODE_SCHEDULER_URL=DEAD_SCHEDULER_URL, NODE_BOOTSTRAP_ROUTERS=DEAD_ROUTERS)

    dry = _install(work, "--dry-run")
    assert dry.returncode == 0
    assert "replace its NODE_SCHEDULER_URL" in dry.stdout
    assert "replace its NODE_BOOTSTRAP_ROUTERS" in dry.stdout

    again = _install(work)
    assert again.returncode == 0, again.stdout[-2000:] + again.stderr[-2000:]
    assert _value(env_file, "NODE_SCHEDULER_URL") == "http://localhost:8000"
    assert _value(env_file, "NODE_BOOTSTRAP_ROUTERS") == "[]"
    out = again.stdout + again.stderr
    assert DEAD_SCHEDULER_URL in out and "public-intelligence.net" in out, out[-2000:]


@posix
def test_a_dead_default_gives_way_to_an_explicit_value(tmp_path: Path) -> None:
    work = _tree(tmp_path)
    env_file = work / "packages/node/.env"
    assert _install(work).returncode == 0
    _plant(
        env_file,
        NODE_SCHEDULER_URL="https://scheduler.public-intelligence.net",
        NODE_BOOTSTRAP_ROUTERS=DEAD_ROUTERS,
    )

    again = _install(
        work,
        "--scheduler-url",
        "https://sched.example.org",
        "--bootstrap-router",
        "tcp/router.example.org:7447",
    )
    assert again.returncode == 0, again.stdout[-2000:] + again.stderr[-2000:]
    assert _value(env_file, "NODE_SCHEDULER_URL") == "https://sched.example.org"
    assert _value(env_file, "NODE_BOOTSTRAP_ROUTERS") == '["tcp/router.example.org:7447"]'


@posix
@pytest.mark.parametrize(
    ("planted", "kept"),
    [
        (
            '["tcp/router.example.org:7447","tcp/bootstrap.public-intelligence.net:7447"]',
            '["tcp/router.example.org:7447"]',
        ),
        (
            '[ "tcp/bootstrap.public-intelligence.net:7447", "tcp/a.example.org:7447",'
            ' "tcp/b.example.org:7447" ]',
            '["tcp/a.example.org:7447","tcp/b.example.org:7447"]',
        ),
    ],
)
def test_a_mixed_router_list_keeps_the_operators_routers(
    tmp_path: Path, planted: str, kept: str
) -> None:
    """Only the dead entries go. A list naming the operator's own router beside a
    pre-D6 one used to be replaced by [] as a whole, so the re-run quietly cut a WAN
    host off from the router its operator had chosen."""
    work = _tree(tmp_path)
    env_file = work / "packages/node/.env"
    assert _install(work).returncode == 0
    _plant(env_file, NODE_BOOTSTRAP_ROUTERS=planted)

    dry = _install(work, "--dry-run")
    assert dry.returncode == 0
    assert f"replace its NODE_BOOTSTRAP_ROUTERS (a pre-D6 default nobody operates) with {kept}" in (
        dry.stdout
    ), dry.stdout[-2000:]

    again = _install(work)
    assert again.returncode == 0, again.stdout[-2000:] + again.stderr[-2000:]
    assert _value(env_file, "NODE_BOOTSTRAP_ROUTERS") == kept
    assert f"replaced with {kept}" in again.stdout + again.stderr


@posix
def test_a_live_value_that_only_resembles_a_dead_one_is_kept(tmp_path: Path) -> None:
    """Matched on the host, not a substring: someone else's domain is not ours."""
    work = _tree(tmp_path)
    env_file = work / "packages/node/.env"
    assert _install(work).returncode == 0
    _plant(env_file, NODE_SCHEDULER_URL="https://mypublic-intelligence.network")

    assert _install(work).returncode == 0
    assert _value(env_file, "NODE_SCHEDULER_URL") == "https://mypublic-intelligence.network"


def test_windows_rerun_replaces_a_known_dead_default() -> None:
    """Static twin of the install.sh tests above (no pwsh here)."""
    assert re.search(
        r'^\$KnownDeadHosts = @\("public-intelligence\.net", '
        r'"scheduler-publicintelligence\.onrender\.com"\)$',
        PS1,
        flags=re.MULTILINE,
    )
    upgrade = PS1[PS1.index("} else {\n", PS1.index("WriteAllText($EnvFile")) :]
    url = upgrade[: upgrade.index("NODE_NETWORK_AUTH_TOKEN")]
    # Explicit value first, then the dead-default replacement, then "Kept".
    given = url.index("ContainsKey('SchedulerUrl')")
    dead = url.index('Test-NamesDeadHost (Get-EnvValue -Path $EnvFile -Key "NODE_SCHEDULER_URL")')
    kept = url.index("[INFO] Kept NODE_SCHEDULER_URL")
    assert given < dead < kept
    assert (
        'Set-EnvLine -Path $EnvFile -Key "NODE_SCHEDULER_URL" -Value $SchedulerUrl'
        in url[dead:kept]
    )

    routers = upgrade[upgrade.index("if ($BootstrapRouter.Count -gt 0) {") :]
    dead_routers = routers.index(
        'Test-NamesDeadHost (Get-EnvValue -Path $EnvFile -Key "NODE_BOOTSTRAP_ROUTERS")'
    )
    # Only the dead entries go; an operator's router in the same list stays.
    assert (
        "$KeptRouters = Remove-DeadRouters $DeadRouters"
        in (routers[dead_routers : dead_routers + 400])
    )
    assert (
        'Set-EnvLine -Path $EnvFile -Key "NODE_BOOTSTRAP_ROUTERS" -Value $KeptRouters'
        in (routers[dead_routers : dead_routers + 400])
    )
    remover = PS1[PS1.index("function Remove-DeadRouters {") :]
    remover = remover[: remover.index("\n}\n")]
    assert "if (Test-NamesDeadHost $Item) { continue }" in remover
    assert "$Kept += $Item" in remover
    assert 'return "[" + ($Kept -join ",") + "]"' in remover
    # Matched on the host, as install.sh does, not as a substring.
    assert "[regex]::Escape($DeadHost)" in PS1 and "'(^|[/.@\"])'" in PS1
