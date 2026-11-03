"""The node id install.sh generates must be one the Scheduler accepts.

The Scheduler refuses a node id that is not `NODE_ID_PATTERN` (at most 128
characters). install.sh builds `node-host-<hostname>`, so a hostname over 118
characters produced a node that could never register.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from pi_shared.mesh_protocol import NODE_ID_PATTERN

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = REPO_ROOT / "install.sh"


def _id_derivation() -> str:
    """The lines of configure_environment that turn `hostname` into NODE_ID_VAL."""
    lines = INSTALL_SH.read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if "HOSTNAME_RAW=$(hostname" in ln)
    end = next(i for i, ln in enumerate(lines) if 'local NODE_ID_VAL="node-host-' in ln)
    body = "\n".join(ln.replace("local ", "", 1) for ln in lines[start : end + 1])
    return body + '\nprintf "%s" "$NODE_ID_VAL"\n'


def _generated_id(tmp_path: Path, hostname: str) -> str:
    fake = tmp_path / "hostname"
    fake.write_text(f"#!/bin/sh\nprintf '%s\\n' '{hostname}'\n", encoding="utf-8")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    bash = shutil.which("bash")
    assert bash is not None
    out = subprocess.run(
        [bash, "-c", _id_derivation()], capture_output=True, text=True, env=env, check=True
    )
    return out.stdout


@pytest.mark.parametrize("hostname", ["laptop", "GPU-Box.lan", "a" * 200, "x" * 118])
def test_the_generated_node_id_is_accepted(tmp_path: Path, hostname: str) -> None:
    node_id = _generated_id(tmp_path, hostname)
    assert re.fullmatch(NODE_ID_PATTERN, node_id), node_id
