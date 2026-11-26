#!/usr/bin/env bash
#
# Run install.sh FOR REAL against a throwaway copy of the working tree, and check
# it produced a node that actually works.
#
# This exists because `verify.sh` ran only `install.sh --dry-run`, and every step
# of that script returns early in dry-run mode *after printing what it would do*:
#
#     if [[ "$DRY_RUN" == "true" ]]; then
#         log_dry_run "Would run: ${VENV_DIR}/bin/pip install -e ..."
#         return 0
#     fi
#
# So the gate exercised the printing and never the doing. CI stayed green for two
# days over an installer that exited 1 on its first write, because the monorepo
# migration renamed `Node/` to `packages/node/` and four scripts were left behind.
# See specs/installer-actually-installs.md.
#
# Deliberately a real `pip install`, not `--no-deps` or a mock: the failure mode
# being guarded against is "the installer produces something that does not work",
# and every cheaper version of this check would have passed against the broken
# installer too.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

WORK="$(mktemp -d 2>/dev/null || mktemp -d -t pi-install)"
# Both forms can fail (a full or read-only TMPDIR). An empty WORK turned every
# "$WORK/..." below into a path from / -- the tree copy included (M-162f154ce9).
if [ -z "$WORK" ] || [ ! -d "$WORK" ]; then
    printf '\033[31mFAIL\033[0m  could not create a scratch directory (mktemp failed)\n'
    exit 1
fi
cleanup() {
    # Stop a --start daemon before deleting the tree its pid file lives in, so a stage
    # that fails mid-flight cannot orphan a running node process.
    if [ -x "$WORK/scripts/launch_host_node.sh" ]; then
        (cd "$WORK" && bash ./scripts/launch_host_node.sh stop >/dev/null 2>&1) || true
    fi
    rm -rf "$WORK"
}
trap cleanup EXIT

fail() { printf '\033[31mFAIL\033[0m  %s\n' "$1"; exit 1; }

# Run "$@" for at most $1 seconds; timeout(1) is not on stock macOS. The --start run
# below had no bound, so a launch that blocked hung the whole gate (M-7d491a9dbb).
with_deadline() {
    local secs="$1" waited=0 pid
    shift
    "$@" &
    pid=$!
    while kill -0 "$pid" 2>/dev/null; do
        if [ "$waited" -ge "$secs" ]; then
            pkill -9 -P "$pid" 2>/dev/null || true
            kill -9 "$pid" 2>/dev/null || true
            wait "$pid" 2>/dev/null
            return 124
        fi
        sleep 1
        waited=$((waited + 1))
    done
    wait "$pid"
}

answers() { curl --noproxy "*" -fsS -m 2 "http://127.0.0.1:$1/health" >/dev/null 2>&1; }

printf 'copying the working tree to %s\n' "$WORK"

# The WORKING TREE, not `git archive HEAD`: a pre-push gate must fail on the code
# in front of it, not on what happens to be committed. Excluding .venv/.git/caches
# so the installer builds its environment from nothing, the way a host's would.
if command -v rsync >/dev/null 2>&1; then
    rsync -a \
        --exclude '.venv' --exclude '.git' --exclude 'node_modules' \
        --exclude '__pycache__' --exclude '*.pyc' \
        "$REPO_ROOT"/ "$WORK"/ || fail "could not copy the tree"
else
    tar -C "$REPO_ROOT" \
        --exclude '.venv' --exclude '.git' --exclude 'node_modules' \
        --exclude '__pycache__' --exclude '*.pyc' \
        -cf - . | tar -C "$WORK" -xf - || fail "could not copy the tree"
fi

# A stale .env or .venv copied in would let a broken installer look successful.
rm -rf "$WORK/packages/node/.env" "$WORK/packages/node/.venv" "$WORK/public-intelligence-node"

printf 'running install.sh for real\n'
if ! (cd "$WORK" && bash ./install.sh > "$WORK/install.log" 2>&1); then
    printf '\n--- installer output ---\n'
    tail -30 "$WORK/install.log"
    fail "install.sh exited non-zero"
fi

# --- what a working install looks like -------------------------------------

ENV_FILE="$WORK/packages/node/.env"
[ -f "$ENV_FILE" ] || fail "installer did not create packages/node/.env"

grep -q '^NODE_ID=' "$ENV_FILE" || fail ".env has no NODE_ID"
# The node's control API fails closed without this (ROADMAP 0.1), so an install
# that omits it produces a node that serves nothing. The deleted duplicate Windows
# installer did exactly that.
grep -qE '^NODE_NETWORK_AUTH_TOKEN=.{16,}' "$ENV_FILE" \
    || fail ".env has no generated NODE_NETWORK_AUTH_TOKEN"

VENV_PY="$WORK/packages/node/.venv/bin/python"
[ -x "$VENV_PY" ] || VENV_PY="$WORK/packages/node/.venv/Scripts/python.exe"
[ -x "$VENV_PY" ] || fail "installer did not create a usable venv at packages/node/.venv"

# The weakest claim worth making: `pip install -e` can succeed and still leave a
# package that cannot be imported.
"$VENV_PY" -c 'import node; import node.main' >/dev/null 2>&1 \
    || fail "the installed interpreter cannot import the node package"

[ -e "$WORK/public-intelligence-node" ] || fail "installer did not create the runner link"

printf '\033[32mOK\033[0m    install.sh produced a working node (env, venv, importable package, runner link)\n'

# --- decision D9: the two secrets stay two secrets ---------------------------
#
# An operator-supplied fleet token must land in NODE_FLEET_TOKEN and must NOT become
# this host's own credential. For one day it did, in both installers, and
# `configure_website_environment` copies that same shell variable into the
# dashboard's .env.local -- so the fleet secret reached a second file as well.
#
# BOTH paths are run, because they write .env through different branches and the
# first version of this check only ran the second one. It passed against a fully
# reintroduced bug: on the upgrade path `.env` already has a token line, so the
# variable the mutation poisoned is never written. A check that cannot fail against
# the defect it names is the W9 pattern, caught here by mutating rather than by
# reading the code and reasoning about it.

FLEET="fleet-token-for-verify-install-only"

# Path 1: a FRESH host handed a fleet token -- the common case, and the one the
# mutation breaks. --force rewrites .env from scratch; --skip-venv keeps it quick.
printf 're-running install.sh with a fleet token, fresh .env (D9)\n'
if ! (cd "$WORK" && bash ./install.sh --fleet-token "$FLEET" --force --skip-venv \
        > "$WORK/install-fresh.log" 2>&1); then
    printf '\n--- installer output ---\n'
    tail -30 "$WORK/install-fresh.log"
    fail "install.sh exited non-zero when given --fleet-token --force"
fi

grep -q "^NODE_FLEET_TOKEN=${FLEET}\$" "$ENV_FILE" \
    || fail "--fleet-token did not reach NODE_FLEET_TOKEN on a fresh install"

FRESH_OWN="$(grep '^NODE_NETWORK_AUTH_TOKEN=' "$ENV_FILE" | cut -d= -f2-)"
[ -n "$FRESH_OWN" ] || fail "fresh install wrote no NODE_NETWORK_AUTH_TOKEN"
[ "$FRESH_OWN" != "$FLEET" ] \
    || fail "this host's own credential IS the fleet secret, which every host on the fleet holds (D9)"

# The leak path, checked separately: a different file, and the part nobody looks at.
# Required to exist (the copy includes packages/website and this run used --force),
# and searched for the secret under ANY key. Before, a missing file, a wrong path or
# a leak under another name all passed (M-02dc2e9dea).
WEB_ENV="$WORK/packages/website/.env.local"
[ -f "$WEB_ENV" ] || fail "the fresh install wrote no dashboard env at packages/website/.env.local"
if grep -qF -- "$FLEET" "$WEB_ENV"; then
    fail "the fleet secret was written to the dashboard env (D9)"
fi

# Path 2: an EXISTING host handed a fleet token later -- the order it happened in
# for real. The fleet token must be added without disturbing the credential the
# Scheduler has already stored for this node.
OWN_BEFORE="$FRESH_OWN"
printf 're-running install.sh with a rotated fleet token, existing .env (D9 upgrade)\n'
if ! (cd "$WORK" && bash ./install.sh --fleet-token "${FLEET}-rotated" --skip-venv \
        > "$WORK/install-upgrade.log" 2>&1); then
    printf '\n--- installer output ---\n'
    tail -30 "$WORK/install-upgrade.log"
    fail "install.sh exited non-zero when given --fleet-token on an existing install"
fi

grep -q "^NODE_FLEET_TOKEN=${FLEET}-rotated\$" "$ENV_FILE" \
    || fail "a rotated --fleet-token did not update NODE_FLEET_TOKEN"
[ "$(grep -c '^NODE_FLEET_TOKEN=' "$ENV_FILE")" = "1" ] \
    || fail ".env has more than one NODE_FLEET_TOKEN line; which one wins is parse order"

OWN_AFTER="$(grep '^NODE_NETWORK_AUTH_TOKEN=' "$ENV_FILE" | cut -d= -f2-)"
[ "$OWN_AFTER" = "$OWN_BEFORE" ] \
    || fail "rotating the fleet token changed this host's own credential (D9)"
# The same leak check after the upgrade path, with the rotated token (M-c4e23b2c8b).
if grep -qF -- "${FLEET}-rotated" "$WEB_ENV"; then
    fail "the rotated fleet secret was written to the dashboard env (D9)"
fi

printf '\033[32mOK\033[0m    install.sh keeps the fleet token and the node credential separate (D9)\n'

# --- single-command host: install.sh --start leaves a LIVE node -------------
#
# The behavioural half of specs/single-command-node-hosting.md. The pytest pins that the
# scripts say the right words; this proves the node actually comes up. Without it,
# --start could parse its flag, print "started", and leave nothing listening -- which is
# ROADMAP D-3, a success-over-a-dead-daemon defect this repo has already shipped once.
#
# Reuses the venv the first install built (--skip-venv) on a high port that will not
# collide with a real node; curl --retry rides out uvicorn's startup.
# A port the OS just handed out, not a fixed 18080: two overlapping gate runs, or a
# node left over from an earlier one, shared it (M-e002a56ad8).
START_PORT="$("$VENV_PY" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')" \
    || fail "could not pick a free port for the --start check"
# Nothing may answer there yet, or the health probe below could be answered by a
# stranger (M-53c9d8fa77).
if answers "$START_PORT"; then
    fail "something already answers GET /health on :${START_PORT} before --start"
fi
printf 're-running install.sh --start on port %s (single-command host)\n' "$START_PORT"
# shellcheck disable=SC2016 # $1/$2 are expanded by the inner bash, not here
if ! with_deadline 300 bash -c 'cd "$1" && NODE_PORT="$2" bash ./install.sh --start --skip-venv --skip-docker --force' \
        _ "$WORK" "$START_PORT" > "$WORK/install-start.log" 2>&1; then
    printf '\n--- installer output ---\n'
    tail -30 "$WORK/install-start.log"
    fail "install.sh --start exited non-zero"
fi

HEALTHY=""
if curl --noproxy "*" -fsS --retry 25 --retry-delay 1 --retry-connrefused -m 60 \
        "http://127.0.0.1:${START_PORT}/health" >/dev/null 2>&1; then
    HEALTHY=1
fi
# Stop the daemon before judging, so a red result never leaves a process behind. The
# stop's own result is checked, and so is the port: it must fall silent, which also
# proves the process that answered was the one this run started (M-8ab0994f14,
# M-53c9d8fa77).
STOP_RC=0
(cd "$WORK" && bash ./scripts/launch_host_node.sh stop >/dev/null 2>&1) || STOP_RC=$?
STOPPED=""
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    if ! answers "$START_PORT"; then
        STOPPED=1
        break
    fi
    sleep 1
done

if [ -z "$HEALTHY" ]; then
    printf '\n--- node log ---\n'
    tail -30 "$WORK/packages/node/node.log" 2>/dev/null || true
    fail "install.sh --start did not leave a node answering GET /health on :${START_PORT}"
fi
[ "$STOP_RC" -eq 0 ] || fail "launch_host_node.sh stop exited ${STOP_RC}"
[ -n "$STOPPED" ] || fail "something still answers on :${START_PORT} after launch_host_node.sh stop"
printf '\033[32mOK\033[0m    install.sh --start left a live node answering /health, and stop ended it\n'

# --- the one-liner: bootstrap.sh clones, installs, and forwards flags -------
#
# Exercises scripts/bootstrap.sh end to end WITHOUT the network: a local git origin
# stands in for GitHub. Proves the three things the curl|bash on-ramp must do -- fetch a
# checkout, run install.sh, and forward the flags a caller passed after `bash -s --`.
# --dry-run keeps it from building a second venv; the forwarded --scheduler-url proves
# arguments survive the hop, because the dry-run echoes the URL it would write.
ORIGIN="$(mktemp -d 2>/dev/null || mktemp -d -t pi-origin)"
BOOT_DIR="$(mktemp -d 2>/dev/null || mktemp -d -t pi-boot)"
rmdir "$BOOT_DIR"  # bootstrap clones into it; it must not pre-exist
cleanup_boot() { rm -rf "$ORIGIN" "$BOOT_DIR"; }
trap 'cleanup_boot; cleanup' EXIT

# Build a real git origin from the working tree so bootstrap.sh clones the code UNDER
# TEST, not whatever is committed. Drop the built venv first so it does not bloat the
# snapshot; the bootstrap check runs --dry-run and never needs it. (.gitignore would
# skip it too, but not depending on that keeps the snapshot small for certain.)
rm -rf "$WORK/packages/node/.venv"
git -C "$WORK" -c init.defaultBranch=main init -q
git -C "$WORK" -c user.name=gate -c user.email=gate@local add -A
git -C "$WORK" -c user.name=gate -c user.email=gate@local commit -q -m "gate snapshot" >/dev/null 2>&1

MARKER="https://scheduler.gate-forwarded.example"
printf 'running bootstrap.sh against a local origin (one-liner wiring)\n'
if ! PI_REPO="$WORK" PI_BRANCH=main PI_DIR="$BOOT_DIR" \
        bash "$WORK/scripts/bootstrap.sh" --dry-run --scheduler-url "$MARKER" \
        > "$ORIGIN/bootstrap.log" 2>&1; then
    printf '\n--- bootstrap output ---\n'
    tail -30 "$ORIGIN/bootstrap.log"
    fail "bootstrap.sh exited non-zero against a local origin"
fi

[ -f "$BOOT_DIR/install.sh" ] || fail "bootstrap.sh did not produce a checkout with install.sh"
grep -q "DRY-RUN" "$ORIGIN/bootstrap.log" \
    || fail "bootstrap.sh did not run install.sh (no dry-run banner in its output)"
grep -q "$MARKER" "$ORIGIN/bootstrap.log" \
    || fail "bootstrap.sh dropped the forwarded --scheduler-url; flags after 'bash -s --' would be lost"
printf '\033[32mOK\033[0m    bootstrap.sh clones, runs install.sh, and forwards flags\n'
