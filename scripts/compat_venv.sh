#!/usr/bin/env bash
#
# compat_venv.sh PYTHON -- build (or reuse) a throwaway venv for another CI
# interpreter, with the three packages installed editable, so verify.sh can run
# the real test suites under it.
#
# verify.sh used to only BYTE-COMPILE the sources under python3.11/3.12. That
# misses everything that is valid syntax but fails when it runs: 889336e put
# `cast(AsyncGenerator[str | bytes | memoryview[int], None], ...)` in a node test,
# `memoryview` is subscriptable only from 3.14, and the node suite failed two tests
# on CI's 3.11 and 3.12 legs while the local gate (3.14) said PASS.
#
# The venv lives at .venv/compat/<PYTHON>, inside the gitignored .venv, so it is
# outside the state fingerprint. It is rebuilt (`venv --clear`) only when the
# interpreter's version or any package's pyproject.toml changes; otherwise reuse
# costs one interpreter start. A failed build exits non-zero, which fails the
# gate step: a venv that could not be built has run nothing.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${1:?usage: compat_venv.sh PYTHON}"
VENV="$REPO_ROOT/.venv/compat/$PYTHON"
STAMP="$VENV/.compat-stamp"

if [ -x "$VENV/bin/python" ]; then
    VPY="$VENV/bin/python"
else
    VPY="$VENV/Scripts/python.exe"
fi

want="$("$PYTHON" - "$REPO_ROOT" <<'EOF'
import hashlib
import sys
from pathlib import Path

root = Path(sys.argv[1])
digest = hashlib.sha256()
for pkg in ("shared", "node", "scheduler"):
    digest.update((root / "packages" / pkg / "pyproject.toml").read_bytes())
print(sys.version.split()[0], digest.hexdigest())
EOF
)" || { echo "compat_venv: $PYTHON could not compute the stamp"; exit 1; }

if [ -f "$STAMP" ] && [ "$(cat "$STAMP")" = "$want" ] && [ -x "$VPY" ]; then
    echo "compat_venv: reusing $VENV ($want)"
    exit 0
fi

echo "compat_venv: building $VENV"
mkdir -p "$REPO_ROOT/.venv/compat" || exit 1
"$PYTHON" -m venv --clear "$VENV" || exit 1
if [ -x "$VENV/bin/python" ]; then VPY="$VENV/bin/python"; else VPY="$VENV/Scripts/python.exe"; fi
"$VPY" -m pip install -q --disable-pip-version-check \
    -e "$REPO_ROOT/packages/shared" \
    -e "$REPO_ROOT/packages/node[dev]" \
    -e "$REPO_ROOT/packages/scheduler[dev]" || exit 1
printf '%s\n' "$want" > "$STAMP"
