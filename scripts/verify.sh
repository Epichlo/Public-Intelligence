#!/usr/bin/env bash
#
# THE gate. This script is the only definition of "does this change pass".
#
# `.github/workflows/ci.yml` invokes this file and nothing else, so CI and local
# cannot drift apart -- there is only one list of checks left in the repo. That
# matters because they *did* drift: CLAUDE.md documented `ruff check <pkg>/src`
# while CI ran the wider `ruff check ./Node ./Scheduler` (pre-monorepo paths),
# the narrower command was run locally, and a lint failure reached main.
#
# Usage:
#   ./scripts/verify.sh              # everything
#   ./scripts/verify.sh --quick      # skip the root E2E suite and the installer
#
# It writes zones/verified/latest.verified.json recording what ran and against which
# tree. A "this is done" claim is checkable against that file, and
# .claude/hooks/require-proof-stop.py checks it automatically: if the bundle's commit
# or fingerprint is not the tree in front of you, the claim is about code that no
# longer exists. This replaces the old .verify-receipt.json -- one artifact, not two,
# because a stale second copy is precisely what a later session reads as current.

set -uo pipefail

cd "$(dirname "$0")/.." || exit 1
REPO_ROOT="$(pwd)"

QUICK=0
[ "${1:-}" = "--quick" ] && QUICK=1

# --- interpreter selection -------------------------------------------------
# ONE interpreter for everything. Before the monorepo migration this needed three
# venvs and the root E2E suite only ran under Node/.venv, because that was the sole
# environment where both packages imported. Now both are installed editable into
# one root .venv, and CI installs them into its system interpreter the same way.
if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
    PY="$REPO_ROOT/.venv/bin/python"
    MODE="root .venv"
elif [ -x "$REPO_ROOT/.venv/Scripts/python.exe" ]; then
    PY="$REPO_ROOT/.venv/Scripts/python.exe"
    MODE="root .venv (windows)"
else
    PY="$(command -v python3 || command -v python)"
    MODE="system interpreter"
fi

# --- environment isolation -------------------------------------------------
# The gate measures THIS TREE, not whatever deployment config the machine running
# it happens to hold. An operator `.env` (or an exported SCHEDULER_* variable)
# used to flow straight into pytest: fail-open auth assertions met a real network
# token and 401'd, and persistence defaults pointed at the live database. Found
# 2026-08-23 as 12 gate failures locally with zero on CI. The packages now refuse
# their dotenv under pytest themselves (scheduler core/config.py mirrors node
# core/configuration.py); this clears the ambient-export path too. Listed
# explicitly rather than `env -i` so PATH/HOME and toolchain discovery survive.
#
# EVERY name either package's Settings reads, not five of them (M-fe697e59f6):
# FLEET_TOKEN, DATABASE_PATH, HOST, NODE_SCHEDULER_URL and the rest reached the
# suites. Both Settings classes match names case-insensitively, so the comparison
# is too. tests/test_verify_gate_records_what_it_ran.py derives the list from the
# Settings classes and fails when a field is added here without its name. Every
# SCHEDULER_* name is cleared whatever it is; NODE_* is NOT swept by prefix, because
# NODE_OPTIONS, NODE_PATH and NODE_EXTRA_CA_CERTS belong to the website's toolchain.
#
# The installer's own environment overrides go too (M-1e180432b3): the real-install
# step runs install.sh, which reads SCHEDULER_URL, INVITE_CODE, NETWORK_AUTH_TOKEN,
# NODE_HOST/NODE_PORT and the PI_* knobs from the caller.
GATE_CLEARS=" BOOTSTRAP_ROUTERS CANARY_CHECK_INTERVAL CORS_ALLOW_ORIGINS
    CREDENTIAL_MAX_TTL_HOURS DATABASE_PATH FLEET_TOKEN HOST INVITE_CODE
    JWT_PRIVATE_KEY_PATH JWT_PRIVATE_KEY_PATH_SECONDARY JWT_PUBLIC_KEY
    JWT_PUBLIC_KEY_PATH JWT_PUBLIC_KEY_PATH_SECONDARY JWT_PUBLIC_KEY_SECONDARY MESH_INFERENCE_ENABLED MESH_INFERENCE_FIRST_REPLY_TIMEOUT
    MESH_INFERENCE_TIMEOUT NETWORK_AUTH_TOKEN NODE_API_PORT NODE_STALE_AFTER
    OLLAMA_HEALTH_TIMEOUT_SECONDS OLLAMA_REQUEST_TIMEOUT_SECONDS OPERATOR_TOKEN PORT
    RATE_LIMIT_CAPACITY RATE_LIMIT_REFILL_PER_SECOND SPLIT_INFERENCE_TIMEOUT
    STALE_SWEEP_INTERVAL ZENOH_GOSSIP_SCOUTING ZENOH_LISTEN_ENDPOINTS
    ZENOH_PEER_ENDPOINTS ZENOH_ROUTER_URL
    NODE_BOOTSTRAP_ROUTERS NODE_COMPLETION_CACHE_MAX_BYTES NODE_COMPLETION_CACHE_TTL_SECONDS
    NODE_CORS_ALLOW_ORIGINS NODE_DEBUG NODE_FLEET_TOKEN NODE_HEARTBEAT_INTERVAL_SECONDS
    NODE_HOST NODE_HOSTNAME NODE_ID NODE_INVITE_CODE NODE_LOG_LEVEL
    NODE_MODEL_REFRESH_INTERVAL_SECONDS NODE_NETWORK_AUTH_TOKEN NODE_NODE_ID
    NODE_OLLAMA_HEALTH_TIMEOUT_SECONDS NODE_OLLAMA_HOST NODE_OLLAMA_REQUEST_TIMEOUT_SECONDS
    NODE_PORT NODE_REGION NODE_REGISTRATION_RETRY_MAX_SECONDS NODE_SCHEDULER_URL
    NODE_ZENOH_CONNECT_TIMEOUT_SECONDS NODE_ZENOH_GOSSIP_SCOUTING
    NODE_ZENOH_MAX_RETRY_INTERVAL_SECONDS NODE_ZENOH_MULTICAST_SCOUTING
    NODE_ZENOH_PEER_ENDPOINTS NODE_ZENOH_ROUTER_URL
    NODE_LOG_MAX_BYTES NODE_START_WAIT_SECONDS PI_PROBE_TIMEOUT_SECONDS
    PI_REPO PI_BRANCH PI_DIR "
GATE_CLEARS="$(printf '%s' "$GATE_CLEARS" | tr -s ' \n' '  ')"
while IFS= read -r name; do
    upper="$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')"
    case "$upper" in
        SCHEDULER_*) unset "$name" ;;
        *) case "$GATE_CLEARS" in *" $upper "*) unset "$name" ;; esac ;;
    esac
done < <(compgen -e)
unset name upper
# PYTHONPATH puts modules ahead of the installed packages, so an ambient one (another
# checkout's src/, say) made the suites import code that is not this tree's. The
# gate installs everything it tests; nothing here needs it.
unset PYTHONPATH

# >>> loopback bypasses proxies
# D21 keeps product traffic to local hosts off HTTP proxies; the TESTS' own clients
# (the openai SDK, urllib, httpx) read HTTP(S)_PROXY too, and none skips 127.0.0.1
# unless NO_PROXY says so. Behind a proxy, or offline with a dead one, the root e2e
# suite failed 14 times on harness traffic alone. Loopback only, added to whatever
# the caller set: remote traffic (the installer's pip) still uses the proxy.
# NO_PROXY and no_proxy are both the caller's, and clients disagree on which they
# read, so when they differ the entries of both are merged into both.
# tests/test_loopback_bypasses_proxy.py cuts this out by its markers.
_pi_no_proxy=""
IFS=',' read -r -a _pi_entries <<< "${NO_PROXY:-},${no_proxy:-},127.0.0.1,localhost,::1"
for _pi_host in "${_pi_entries[@]}"; do
    _pi_host="${_pi_host// /}"
    [ -n "$_pi_host" ] || continue
    # Quoted, so an entry of `*` is a literal, not a pattern that matches anything.
    case ",$_pi_no_proxy," in *,"$_pi_host",*) ;; *) _pi_no_proxy="${_pi_no_proxy:+$_pi_no_proxy,}$_pi_host" ;; esac
done
export NO_PROXY="$_pi_no_proxy" no_proxy="$_pi_no_proxy"
unset _pi_no_proxy _pi_host _pi_entries
# <<< loopback bypasses proxies

# --- result tracking -------------------------------------------------------
# Every step runs even after one fails, mirroring CI's `fail-fast: false`. One
# run should show you everything that is wrong, not just the first thing.
FAILED=()
PASSED=()
# Skipped steps are tracked and REPORTED, not merely printed and forgotten. A gate
# that quietly omits checks while printing PASS is the exact failure this file has
# now hit three times (tests/ unlinted, tests/ untyped, the website unchecked). The
# summary names what did not run, and the receipt records it, so "it passed" and
# "it passed everything" stay distinguishable.
SKIPPED=()
declare -a RECEIPT_STEPS

run_step() {
    local name="$1"; shift
    printf '\n\033[1m── %s\033[0m\n' "$name"
    if "$@"; then
        PASSED+=("$name")
        RECEIPT_STEPS+=("{\"step\":\"$name\",\"result\":\"pass\"}")
        return 0
    fi
    FAILED+=("$name")
    RECEIPT_STEPS+=("{\"step\":\"$name\",\"result\":\"FAIL\"}")
    return 0
}

# --- the tree being measured -----------------------------------------------
# Commit, fingerprint and dirtiness come from ONE call to the helper, which runs git
# from its trusted directories with config scrubbed (D14). A bare `git` here was
# whatever came first on PATH, so a fake one could record any commit it liked.
#
# Read BEFORE the first check and again after the last. They used to be read once,
# after every check, so an edit made while pytest ran was stamped with a PASS earned
# by the code before it (M-7e00c6d3c0, M-08ba5ac7cc). The bundle records the BEFORE
# reading -- the tree the checks started on -- and a tree that changed during the
# run fails the gate: no single tree passed every check.
#
# A helper that fails, or prints something that is not `COMMIT FINGERPRINT DIRTY`,
# fails the gate too, with its stderr shown. It used to be swallowed into
# `state_fingerprint: unknown` beside `verdict: pass` (M-9f99567d36).
RECEIPT_ERRORS=()
read_receipt() {  # read_receipt LABEL -> sets RECEIPT_SHA RECEIPT_FP RECEIPT_DIRTY
    local label="$1" out err rc=0 extra=""
    err="$(mktemp "${TMPDIR:-/tmp}/verify-receipt.XXXXXX")" || err=/dev/null
    out="$("$PY" "$REPO_ROOT/scripts/state_fingerprint.py" --receipt "$REPO_ROOT" 2>"$err")" || rc=$?
    RECEIPT_SHA=""; RECEIPT_FP=""; RECEIPT_DIRTY=""
    read -r RECEIPT_SHA RECEIPT_FP RECEIPT_DIRTY extra <<<"$out"
    if [ "$rc" -ne 0 ] || [ -z "$RECEIPT_SHA" ] || [ -z "$RECEIPT_FP" ] || [ -n "$extra" ] \
            || { [ "$RECEIPT_DIRTY" != "true" ] && [ "$RECEIPT_DIRTY" != "false" ]; }; then
        RECEIPT_ERRORS+=("$label: state_fingerprint.py --receipt exited $rc and printed '$out'")
        printf '\033[31mstate fingerprint (%s) failed:\033[0m exit %s, output %q\n' "$label" "$rc" "$out"
        [ "$err" != /dev/null ] && sed 's/^/    /' "$err"
        RECEIPT_SHA="unknown"; RECEIPT_FP="unknown"; RECEIPT_DIRTY="true"
    fi
    [ "$err" != /dev/null ] && rm -f "$err"
    return 0
}

read_receipt "before the checks"
SHA="$RECEIPT_SHA"
FINGERPRINT="$RECEIPT_FP"
DIRTY="$RECEIPT_DIRTY"

# >>> gate summary helpers
# VERIFY.md: "A check you could not run is UNVERIFIED, never PASS." A step whose own
# tests skipped is recorded as `pass (N UNVERIFIED)`, and the summary says
# `PASS with N UNVERIFIED` and lists them. The receipt's `verdict` stays "pass" --
# the Stop hook's contract (D14) -- and its `skipped` list names every one.
# tests/test_gate_reports_vitest_skips.py cuts these out by their markers and runs them.

# Mark step NAME, if it passed, as having COUNT tests that did not run.
mark_step_unverified() {
    local name="$1" count="$2" i
    [ "$count" -gt 0 ] || return 0
    for i in "${!RECEIPT_STEPS[@]}"; do
        if [ "${RECEIPT_STEPS[$i]}" = "{\"step\":\"$name\",\"result\":\"pass\"}" ]; then
            RECEIPT_STEPS[i]="{\"step\":\"$name\",\"result\":\"pass ($count UNVERIFIED)\"}"
        fi
    done
}

# The summary for a run with no failures. Args: commit, dirty (true|false).
print_pass_summary() {
    local sha="$1" dirty="$2" s
    local tree=""
    [ "$dirty" = "true" ] && tree=" (dirty tree)"
    if [ ${#SKIPPED[@]} -eq 0 ]; then
        printf '\033[32mPASS\033[0m  %d checks  commit %s%s\n' "${#PASSED[@]}" "${sha:0:8}" "$tree"
    else
        printf '\033[33mPASS with %d UNVERIFIED\033[0m  %d checks  commit %s%s\n' \
            "${#SKIPPED[@]}" "${#PASSED[@]}" "${sha:0:8}" "$tree"
    fi
    [ "$dirty" = "true" ] && printf '      receipt covers HEAD, but the tree has uncommitted changes\n'
    if [ ${#SKIPPED[@]} -gt 0 ]; then
        printf '\033[33m      %d check(s) DID NOT RUN, so they are UNVERIFIED, not passed:\033[0m\n' "${#SKIPPED[@]}"
        for s in "${SKIPPED[@]}"; do printf '        - %s\n' "$s"; done
        printf '      this PASS is weaker than a CI PASS, which runs all of them\n'
    fi
    return 0
}

# The summary for a run with failures. A FAIL does not excuse listing what did not
# run: the skipped checks are printed here exactly as on the PASS path.
print_fail_summary() {
    local f s
    printf '\033[31mFAIL\033[0m  %d of %d checks failed:\n' "${#FAILED[@]}" "$(( ${#FAILED[@]} + ${#PASSED[@]} ))"
    for f in "${FAILED[@]}"; do printf '        - %s\n' "$f"; done
    if [ ${#SKIPPED[@]} -gt 0 ]; then
        printf '\033[33m      %d check(s) DID NOT RUN, so they are UNVERIFIED, not passed:\033[0m\n' "${#SKIPPED[@]}"
        for s in "${SKIPPED[@]}"; do printf '        - %s\n' "$s"; done
    fi
    return 0
}
# <<< gate summary helpers

printf '\033[1mverify\033[0m  mode=%s  python=%s\n' "$MODE" "$("$PY" -V 2>&1)"

# --- lint ------------------------------------------------------------------
# Both packages including their tests. Each carries a byte-identical
# [tool.ruff] block; tests/test_source_parity.py fails if they diverge.
run_step "ruff check"        "$PY" -m ruff check ./packages
run_step "ruff format"       "$PY" -m ruff format --check ./packages

# The root tests/ directory was linted by NOTHING until ROADMAP 2.9. This file is
# "the only definition of does this pass", and a whole directory of cross-package
# tests -- the wire contract, the parity ratchets, the installer checks -- sat
# outside that definition while appearing to be inside it.
#
# It borrows the scheduler package's config rather than adding a third copy of the
# [tool.ruff] block at the repo root; tests/test_source_parity.py exists to stop
# exactly that kind of duplication drifting. It is also why a bare
# `ruff format ./tests` reformats at ruff's default 88 columns instead of this
# repo's 100 -- always pass --config.
RUFF_CFG="packages/scheduler/pyproject.toml"
run_step "ruff check (tests)"  "$PY" -m ruff check ./tests --config "$RUFF_CFG"
run_step "ruff format (tests)" "$PY" -m ruff format --check ./tests --config "$RUFF_CFG"

# scripts/ was the THIRD directory sitting outside the gate while appearing to be
# inside it -- after packages/tests (2.9) and the website (C6). It contains this
# file. Pointing ruff at it found 3 errors and 4 unformatted files, and one of the
# errors was `Path.read_text()` with no encoding *in generate_status.py*: the same
# platform-default bug 2.9 added PLW1514 to catch, surviving in the script that
# produces STATUS.md, because the rule was only ever aimed at packages/ and tests/.
#
# The pattern is now three for three: every time a directory has been added to this
# file, the defect found was the check's ABSENCE, not a check's failure.
run_step "ruff check (scripts)"  "$PY" -m ruff check ./scripts --config "$RUFF_CFG"
run_step "ruff format (scripts)" "$PY" -m ruff format --check ./scripts --config "$RUFF_CFG"

# .claude/hooks/ decides whether a task is allowed to COMPLETE. It is the last code
# in this repo that should be exempt from the gate, and it was very nearly exempt by
# accident: the ratchet in tests/test_source_parity.py skipped any directory whose
# name starts with a dot, so these files would have sat outside "the only definition
# of does this pass" while appearing to be inside it. That is the same silent-partial
# failure as tests/ (2.9), the website (C6) and scripts/ (C7) -- four for four now.
# The ratchet was widened to walk dotted directories in the same change.
#
# .claude/worktrees/ is excluded, and only it: the harness nests a full checkout of
# this repo there for each verifier subagent. Linting that copy reported 316 errors
# from code that is not this tree. tests/test_agent_worktrees_are_not_source.py.
run_step "ruff check (hooks)"  "$PY" -m ruff check ./.claude --extend-exclude .claude/worktrees --config "$RUFF_CFG"
run_step "ruff format (hooks)" "$PY" -m ruff format --check ./.claude --extend-exclude .claude/worktrees --config "$RUFF_CFG"
# That exclusion, and every other skip of an ignored path, assumes nothing ignored is
# tracked. A force-added file under .claude/worktrees/ would ship unlinted, so a
# tracked-but-ignored file fails the gate. Trusted git. tests/test_no_tracked_file_is_ignored.py.
run_step "tracked ignored files" "$PY" "$REPO_ROOT/scripts/check_tracked_ignored.py" "$REPO_ROOT"

# .remediation/ holds the repository audit's tooling -- the inventory and dependency
# -graph builders, and whatever scripts the discovery phases add. It writes the
# ledger that later phases treat as fact, so a bug here is a bug in the evidence.
# Linted for the same reason .claude/hooks/ is: code that decides what counts as
# true does not get to sit outside the definition of "does this pass".
if [ -d "$REPO_ROOT/.remediation" ]; then
    run_step "ruff check (remediation)"  "$PY" -m ruff check ./.remediation --config "$RUFF_CFG"
    run_step "ruff format (remediation)" "$PY" -m ruff format --check ./.remediation --config "$RUFF_CFG"
fi

# experimental/ is LINTED, COLLECTED and RUN, as its own step. ROADMAP C2 asked to
# exclude it from the gate; excluding it entirely would let ~2,000 lines rot, and
# linting is free. What C2 actually wanted was for the reported test count to mean
# something -- so the experimental run is a separate step, and the shipping suites'
# counts below never include it.
run_step "ruff check (experimental)"  "$PY" -m ruff check ./experimental --config "$RUFF_CFG"
run_step "ruff format (experimental)" "$PY" -m ruff format --check ./experimental --config "$RUFF_CFG"

# COLLECT the quarantined tests without RUNNING them. This is the difference
# between "not in the gate" and "dead".
#
# When C2 first moved these, their imports still pointed at `node.core.transport`
# and friends -- modules that had just been moved out from under them. All 41 tests
# were unrunnable, and linting could not tell, because a stale import is valid
# syntax. "Kept for v2" had quietly become "deleted with extra steps".
#
# --collect-only imports every module and reports nothing as passed, so the
# shipping test count stays honest (C2's actual goal) while an unimportable
# quarantined test still fails the gate.
run_step "pytest --collect-only (experimental)" \
    "$PY" -m pytest ./experimental --collect-only -q

# And RUN them (2026-11-19). Collected-only, a test strengthened against a mutation
# protected nothing: the gate never executed it. 36 tests, about 8 seconds. Their own
# step, so a failure names experimental/ and the shipping counts stay unmixed.
run_step "pytest (experimental, unshipped)" "$PY" -m pytest ./experimental -q

# The gate lints its own scripts. CI already installs shellcheck on Linux but
# never ran it; a `[ "$x" != "PATTERN"* ]` comparison that silently never matched
# sat in this very file until shellcheck was pointed at it.
# Look in the venv FIRST. shellcheck is a dev dependency of both packages now
# (shellcheck-py), so a correctly set-up clone has it -- but the venv's bin
# directory is not on PATH unless someone activated it, and `command -v` alone
# therefore skipped this check on every run in this repository's history. It was
# reported honestly as DID NOT RUN, which is why nobody was misled; it is still a
# check that had never executed anywhere.
SHELLCHECK=""
if [ -x "$REPO_ROOT/.venv/bin/shellcheck" ]; then
    SHELLCHECK="$REPO_ROOT/.venv/bin/shellcheck"
elif command -v shellcheck >/dev/null 2>&1; then
    SHELLCHECK="shellcheck"
fi

if [ -n "$SHELLCHECK" ]; then
    run_step "shellcheck" "$SHELLCHECK" scripts/verify.sh scripts/install-hooks.sh \
        scripts/verify_install.sh scripts/launch_host_node.sh scripts/bootstrap.sh scripts/compat_venv.sh install.sh
else
    printf '\n\033[33m── shellcheck (skipped: not installed)\033[0m\n'
    SKIPPED+=("shellcheck")
fi

# --- other interpreters ----------------------------------------------------
# The gate runs ONE interpreter. CI runs three (3.11, 3.12, 3.14) on three
# operating systems. That difference is not theoretical: this gate once reported
# PASS on 25 checks while the very next CI run went red on six of nine legs,
# because `api/openai.py` resolved a TYPE_CHECKING-only name in an annotation --
# fatal at definition time before 3.14, invisible on 3.14, which was the local
# interpreter. The local gate could not have caught it.
#
# `tests/test_runtime_annotations_resolve.py` now asks that specific question
# directly on any interpreter, which is the better fix and the reason this step is
# a cheap backstop rather than a full second test run. Byte-compiling every shipped
# source file under each OTHER locally available CI interpreter costs ~0.2s and
# catches the general class: syntax and version incompatibilities that the one
# interpreter in this venv cannot see. It needs no dependencies installed, which is
# why it can run against a bare system python.
#
# Interpreters that are not installed here are REPORTED as not run, never assumed
# green. 3.14 is usually absent locally and is a real CI leg.
OTHER_PYTHONS=()
for v in 3.11 3.12 3.14; do
    if [ "$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')" = "$v" ]; then
        continue  # already covered by every other step in this gate
    fi
    if command -v "python$v" >/dev/null 2>&1; then
        OTHER_PYTHONS+=("python$v")
    else
        SKIPPED+=("compile under python$v (not installed)")
    fi
done

for other in ${OTHER_PYTHONS[@]+"${OTHER_PYTHONS[@]}"}; do
    run_step "compile under $other" "$other" -m compileall -q \
        packages/scheduler/src packages/node/src packages/shared/src
done

# Compiling is not running: 889336e's `cast(...memoryview[int]...)` compiled on 3.11
# and raised TypeError when the node suite ran it there. So the suites themselves run
# under each OLDER CI interpreter found here, in a cached venv (scripts/compat_venv.sh).
# Not on GitHub Actions, where each interpreter is already its own matrix leg.
for v in 3.11 3.12; do
    other="python$v"
    [ "$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')" = "$v" ] && continue
    if [ "${GITHUB_ACTIONS:-}" = "true" ]; then SKIPPED+=("suites under $other (CI matrix leg)"); continue; fi
    if ! command -v "$other" >/dev/null 2>&1; then SKIPPED+=("suites under $other (not installed)"); continue; fi
    CPY="$REPO_ROOT/.venv/compat/$other/bin/python"
    run_step "venv under $other" bash "$REPO_ROOT/scripts/compat_venv.sh" "$other"
    run_step "pytest (node) under $other" "$CPY" -m pytest packages/node/tests -q
    run_step "pytest (scheduler) under $other" "$CPY" -m pytest packages/scheduler/tests -q
    if [ "$QUICK" -eq 0 ]; then
        run_step "pytest (root e2e) under $other" "$CPY" -m pytest tests -q
    else
        SKIPPED+=("pytest (root e2e) under $other (--quick)")
    fi
done

# --- types -----------------------------------------------------------------
# Both packages set strict = true. This was configured and never run, which is
# how a `logger.warning(msg, error=...)` TypeError shipped on a startup path.
#
# And then it was run WITHOUT the configuration: mypy reads its config from the
# current directory, which is the repo root, which has none. `mypy -v` said
# "Config File: Default" -- strict mode had never applied here, and the Scheduler's
# own file found 6 errors the gate had been passing (M-9f554f3fc5). Each package's own file is
# named explicitly. packages/shared has no [tool.mypy] block, so it gets --strict.
NODE_MYPY=(--config-file packages/node/pyproject.toml)
SCHEDULER_MYPY=(--config-file packages/scheduler/pyproject.toml)
run_step "mypy (shared)"     "$PY" -m mypy --strict packages/shared/src
run_step "mypy (node)"       "$PY" -m mypy "${NODE_MYPY[@]}" packages/node/src
run_step "mypy (scheduler)"  "$PY" -m mypy "${SCHEDULER_MYPY[@]}" packages/scheduler/src

# mypy is platform-aware, so a POSIX-only call is only an error when it checks as
# Windows. Running this locally rather than discovering it on a Windows runner:
# the first Windows type-check found `os.getloadavg()` behind a bare `except`
# whose fallback published a RANDOM cpu figure into the telemetry mesh, and an
# `os.getgid()` call. There is a Windows installer, so these were reachable.
run_step "mypy (node, win32)"      "$PY" -m mypy "${NODE_MYPY[@]}" packages/node/src --platform win32
run_step "mypy (scheduler, win32)" "$PY" -m mypy "${SCHEDULER_MYPY[@]}" packages/scheduler/src \
    --platform win32

# The root tests/ directory. 2.9 closed the lint half of this gap and named the type
# half as a known gap; ROADMAP C7 closes it.
#
# This only checks anything because both packages now ship a PEP 561 `py.typed`
# marker. Without it mypy answered `module is installed, but missing library stubs`
# for all 26 imports tests/ makes into node and scheduler -- so a type-check step
# here would have verified the test files' own local variables and NOTHING about
# the contract they assert. Adding the step without the marker would have been a
# check that reports success for doing nothing, which is worse than no check.
#
# With its own config: it used to run with none ("Config File: Default"), which
# reports almost nothing. tests/mypy.ini is full strict and puts scripts/ on the
# mypy path; the file says why.
run_step "mypy (tests)" "$PY" -m mypy --config-file tests/mypy.ini tests

# The package test suites, under each package's own strict config -- the one its src
# is held to. These were never type-checked: the first run found 216 errors in the
# scheduler's tests (with its `tests.*` override, which switched disallow_untyped_defs
# off, removed) and 74 in the node's. All were fixed; there is no allowlist.
# tests/test_mypy_checks_every_test_suite.py fails if a suite drops out of the gate,
# is checked with an --exclude, or its package config loosens mypy for tests.
run_step "mypy (node tests)"      "$PY" -m mypy "${NODE_MYPY[@]}" packages/node/tests
run_step "mypy (scheduler tests)" "$PY" -m mypy "${SCHEDULER_MYPY[@]}" packages/scheduler/tests

# Every tree above, checked as Windows too, for the reason given at the src win32
# steps. The tests were not, so 12 POSIX-only calls (signal.SIGKILL, os.killpg,
# os.getuid) passed every local gate and failed only on the Windows CI legs (D23).
# tests/test_mypy_checks_every_test_suite.py fails if a tree checked natively is
# not also checked here.
run_step "mypy (shared, win32)"   "$PY" -m mypy --strict packages/shared/src --platform win32
run_step "mypy (tests, win32)"    "$PY" -m mypy --config-file tests/mypy.ini tests --platform win32
run_step "mypy (node tests, win32)" "$PY" -m mypy "${NODE_MYPY[@]}" packages/node/tests \
    --platform win32
run_step "mypy (scheduler tests, win32)" "$PY" -m mypy "${SCHEDULER_MYPY[@]}" \
    packages/scheduler/tests --platform win32

# --- tests -----------------------------------------------------------------
# Branch coverage, reported not gated: the point is seeing which branches a
# change left unexecuted, which is how an untested regex and an untested except
# branch both slipped through.
#
# --cov takes a PATH, not the module name. `--cov=node` silently measures nothing
# (0%) when pytest is invoked from the repo root rather than the package dir, because
# the module resolves before the source filter is applied.
run_step "pytest (node)" "$PY" -m pytest packages/node/tests -q \
    --cov=packages/node/src/node --cov-branch --cov-report=term-missing:skip-covered --cov-fail-under=0
run_step "pytest (scheduler)" "$PY" -m pytest packages/scheduler/tests -q \
    --cov=packages/scheduler/src/scheduler --cov-branch --cov-report=term-missing:skip-covered \
    --cov-fail-under=0

if [ "$QUICK" -eq 0 ]; then
    # Cross-package tests: the node/scheduler wire contract and the duplicate-module
    # ratchets. Kept as a separate suite because they assert relationships BETWEEN
    # the packages rather than the behaviour of either one.
    run_step "pytest (root e2e)" "$PY" -m pytest tests -q
else
    # Listed, not only flagged by quick_mode: a reader of `verdict` and `skipped`
    # alone read a --quick PASS as complete (M-caa57b01f0).
    SKIPPED+=("pytest (root e2e) (--quick)")
fi

# --- NAT traversal (ROADMAP 1.5, D24) --------------------------------------
# A real Scheduler and a real Node behind a kernel NAT built from network
# namespaces, with a negative control that must fail. Needs Linux, root, `ip` and
# `iptables`. As root it runs directly. In CI, where `sudo -n` works, it runs
# through sudo. Anywhere else it is UNVERIFIED: the gate never escalates on a
# developer's machine, where a cached sudo would turn into a root run nobody asked
# for. verify_nat.py exits 3 when it cannot run, which is UNVERIFIED too, never a
# pass. tests/test_verify_nat.py cuts out the block below by its markers.
# >>> nat traversal mode
nat_mode() {
    if [ "$(uname -s)" != "Linux" ]; then
        echo "skip:network namespaces are Linux-only"; return 0
    fi
    if ! command -v ip >/dev/null 2>&1 || ! command -v iptables >/dev/null 2>&1; then
        echo "skip:no ip or iptables on PATH"; return 0
    fi
    if [ "$(id -u)" = "0" ]; then echo "root"; return 0; fi
    if [ "${CI:-}" = "true" ] && sudo -n true >/dev/null 2>&1; then echo "sudo"; return 0; fi
    echo "skip:needs root (the gate escalates with sudo only in CI)"
}
# <<< nat traversal mode
NAT_STEP="NAT traversal (kernel namespaces)"
if [ "$QUICK" -eq 1 ]; then
    SKIPPED+=("$NAT_STEP (--quick)")
else
    NAT_MODE="$(nat_mode)"
    if [ "${NAT_MODE%%:*}" = "skip" ]; then
        SKIPPED+=("$NAT_STEP (${NAT_MODE#skip:})")
    else
        printf '\n\033[1m── %s\033[0m\n' "$NAT_STEP"
        NAT_PREFIX=()
        [ "$NAT_MODE" = "sudo" ] && NAT_PREFIX=(sudo -n)
        nat_rc=0
        ${NAT_PREFIX[@]+"${NAT_PREFIX[@]}"} "$PY" "$REPO_ROOT/scripts/verify_nat.py" || nat_rc=$?
        if [ "$nat_rc" -eq 3 ]; then
            SKIPPED+=("$NAT_STEP (verify_nat.py could not run here)")
        elif [ "$nat_rc" -eq 0 ]; then
            PASSED+=("$NAT_STEP")
            RECEIPT_STEPS+=("{\"step\":\"$NAT_STEP\",\"result\":\"pass\"}")
        else
            FAILED+=("$NAT_STEP")
            RECEIPT_STEPS+=("{\"step\":\"$NAT_STEP\",\"result\":\"FAIL\"}")
        fi
    fi
fi

# --- website ---------------------------------------------------------------
# 4,270 lines that were checked by NOTHING: package.json had a `lint` script this
# file never invoked, and no `test` script at all. Every proxy route -- including
# the credential forwarding added in 2.6 -- was verified only by reading it.
#
# Skipped loudly when node_modules is absent, same as shellcheck above. A Python
# contributor should not need a Node toolchain to run the gate; CI installs it and
# therefore always runs these. The cost is stated rather than hidden: on a machine
# without the dependencies, a local PASS is weaker than a CI PASS, and the line
# below says which checks did not run.
WEBSITE_DIR="$REPO_ROOT/packages/website"
if [ -d "$WEBSITE_DIR/node_modules" ]; then
    run_step "website lint" npm --prefix "$WEBSITE_DIR" run --silent lint
    # `tsc` was ruled OUT of the gate by specs/the-gate-sees-the-website.md, on the
    # argument that "eslint with the TypeScript plugin catches the errors that were
    # actually present". That argument was true when it was written and is FALSE:
    # the first time tsc was pointed at this tree it found 4 errors eslint had
    # passed clean, in a test file the gate was already running.
    #
    # eslint checks lint rules; it does not type-check. Those are different jobs and
    # the spec conflated them. The cost is one more toolchain step, which is already
    # paid for by the two above it.
    run_step "website types" npm --prefix "$WEBSITE_DIR" run --silent typecheck
    # Vitest exits 0 when a test skips, so a skipped check looked exactly like a
    # passed one: the LAN-peer checks in dashboard-processes.test.ts skip on any
    # runner with no non-loopback IPv4 address (many CI runners, a laptop offline),
    # and the receipt said "website tests: pass" over them. The JSON report lets
    # scripts/vitest_skips.py name every test that did not run, and each lands in
    # SKIPPED as UNVERIFIED -- in CI too, which is where a runner without a LAN
    # interface reports it. An unreadable report fails the step: not knowing what
    # ran is not a pass.
    VITEST_JSON="$(mktemp -t pi-vitest.XXXXXX)"
    run_step "website tests" npm --prefix "$WEBSITE_DIR" run --silent test -- \
        --reporter=default --reporter=json --outputFile.json="$VITEST_JSON"
    if VITEST_SKIPS="$("$PY" -I "$REPO_ROOT/scripts/vitest_skips.py" "$VITEST_JSON")"; then
        WEBSITE_UNVERIFIED=0
        while IFS= read -r skip; do
            if [ -n "$skip" ]; then
                SKIPPED+=("$skip")
                WEBSITE_UNVERIFIED=$((WEBSITE_UNVERIFIED + 1))
            fi
        done <<<"$VITEST_SKIPS"
        mark_step_unverified "website tests" "$WEBSITE_UNVERIFIED"
    else
        FAILED+=("website test skip report")
        RECEIPT_STEPS+=("{\"step\":\"website test skip report\",\"result\":\"FAIL\"}")
    fi
    rm -f "$VITEST_JSON"

    # >>> browser step
    # The dashboard in a real browser (ROADMAP N2, D25): the walkthrough's real
    # processes behind the built site, driven by Chromium (or the system's Chrome).
    # Exit 3 is "no browser here" and lands in SKIPPED with the script's reason,
    # never in PASSED. A pass records which browser ran it.
    BROWSER_STEP="dashboard in a real browser"
    if [ "$QUICK" -eq 1 ]; then
        SKIPPED+=("$BROWSER_STEP (--quick)")
    else
        printf '\n\033[1m── %s\033[0m\n' "$BROWSER_STEP"
        BROWSER_OUT="$(mktemp -t pi-browser.XXXXXX)"
        browser_rc=0
        "$PY" "$REPO_ROOT/scripts/verify_browser.py" >"$BROWSER_OUT" 2>&1 || browser_rc=$?
        cat "$BROWSER_OUT"
        if [ "$browser_rc" -eq 3 ]; then
            reason="$(sed -n 's/^CANNOT RUN: //p' "$BROWSER_OUT" | head -n 1)"
            SKIPPED+=("$BROWSER_STEP (${reason:-verify_browser.py could not run here})")
        elif [ "$browser_rc" -eq 0 ]; then
            used="$(sed -n 's/^ *browser: //p' "$BROWSER_OUT" | head -n 1 | tr -d '"\134')"
            PASSED+=("$BROWSER_STEP")
            RECEIPT_STEPS+=("{\"step\":\"$BROWSER_STEP\",\"result\":\"pass\",\"browser\":\"$used\"}")
        else
            FAILED+=("$BROWSER_STEP")
            RECEIPT_STEPS+=("{\"step\":\"$BROWSER_STEP\",\"result\":\"FAIL\"}")
        fi
        rm -f "$BROWSER_OUT"
    fi
    # <<< browser step
else
    printf '\n\033[33m── website lint + tests (skipped: packages/website/node_modules absent)\033[0m\n'
    printf '   run: npm ci --prefix packages/website\n'
    SKIPPED+=("website lint + tests")
fi

# --- security --------------------------------------------------------------
# -ll gates on MEDIUM and above only. This codebase legitimately shells out
# (nvidia-smi, ioreg, docker, git) and wraps optional hardware probes in broad
# try/except, which bandit flags at LOW as B404/B603/B607/B110.
# packages/shared/src too: pi_shared runs inside both services (mesh auth and
# protocol), and the step had kept the two-package list from before it existed
# (found 2026-11-25 from M-c7877ecd8d, the same gap for an earlier shared copy).
run_step "bandit" "$PY" -m bandit -r ./packages/node/src ./packages/scheduler/src \
    ./packages/shared/src -x tests -ll -q

# --- installer -------------------------------------------------------------
# `case` rather than `[ "$x" != "MINGW64_NT"* ]`: test(1) compares literally and
# never globs, so that form silently ran the POSIX installer on Windows runners.
IS_WINDOWS=0
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) IS_WINDOWS=1 ;; esac

# Each check left out says so, and why (M-1525dbb846): --quick, a Windows runner and
# a tree without install.sh all used to drop both steps with an empty `skipped`.
INSTALL_SKIP=""
if [ "$QUICK" -eq 1 ]; then
    INSTALL_SKIP="--quick"
elif [ "$IS_WINDOWS" -eq 1 ]; then
    INSTALL_SKIP="windows"
elif [ ! -f ./install.sh ]; then
    INSTALL_SKIP="install.sh absent"
fi
if [ -n "$INSTALL_SKIP" ]; then
    printf '\n\033[33m── installer checks (skipped: %s)\033[0m\n' "$INSTALL_SKIP"
    SKIPPED+=("install.sh --dry-run ($INSTALL_SKIP)" "install.sh (real, throwaway copy) ($INSTALL_SKIP)")
fi

# The real install does network installs, and had no bound: a stalled pip hung the
# gate before any receipt was written (M-262c7c1bf6). It now fails after
# VERIFY_INSTALL_DEADLINE seconds (default 1800, several times a normal run), and
# the whole process group goes -- pip is the installer's child, not the step itself.
# A value that is not a positive integer fails the step rather than unbounding it.
# One copy, from the audit branch, since the branches merged (docs/MERGE_NOTES.md);
# tests/test_gate_installer_fails_closed.py cuts this out by its markers.
# >>> installer deadline
VERIFY_INSTALL_DEADLINE="${VERIFY_INSTALL_DEADLINE-1800}"
# shellcheck disable=SC2329  # invoked through run_step
with_deadline() {  # with_deadline SECONDS CMD... -> CMD's status, or 124 on timeout
    local secs="$1" waited=0 pid
    shift
    case "$secs" in
        ''|*[!0-9]*|0) printf 'deadline %q is not a positive whole number of seconds\n' "$secs"; return 2 ;;
    esac
    # Job control gives the command its own process group, so the group can be
    # killed whole. Its stdin is /dev/null, as for any background job without it.
    set -m
    "$@" < /dev/null &
    pid=$!
    set +m
    # That group is also outside the terminal's foreground group, so Ctrl-C (sent to
    # that group) stopped the gate and left the installer and its pip running. On INT
    # or TERM, kill the installer's group, then exit 130 / 143 so the gate stops too
    # (tests/test_gate_interrupt_kills_the_installer.py). PIPE is ignored meanwhile:
    # in the installer step this runs in `with_deadline ... 2>&1 | tee`, tee dies of
    # the same signal, and bash's own "Terminated" report to the dead pipe killed
    # this shell by SIGPIPE before the trap could run.
    # shellcheck disable=SC2064  # $pid is expanded now, on purpose
    trap "_deadline_interrupted INT $pid" INT
    # shellcheck disable=SC2064
    trap "_deadline_interrupted TERM $pid" TERM
    trap '' PIPE
    while kill -0 "$pid" 2>/dev/null; do
        if [ "$waited" -ge "$secs" ]; then
            printf '\n\033[31mtimed out after %ss:\033[0m %s\n' "$secs" "$*"
            kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
            sleep 2
            kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null
            wait "$pid" 2>/dev/null
            trap - INT TERM PIPE
            return 124
        fi
        sleep 1
        waited=$((waited + 1))
    done
    local rc=0
    wait "$pid" || rc=$?
    trap - INT TERM PIPE
    return "$rc"
}
# shellcheck disable=SC2329  # invoked by the traps in with_deadline
_deadline_interrupted() {  # _deadline_interrupted SIGNAL PID
    kill -TERM -- "-$2" 2>/dev/null || kill -TERM "$2" 2>/dev/null
    sleep 1
    kill -KILL -- "-$2" 2>/dev/null || kill -KILL "$2" 2>/dev/null
    trap - INT TERM PIPE
    # Exit, in the main shell or in the installer step's pipeline subshell. Not a
    # re-raise: bash 3.2 (macOS) has no $BASHPID to raise it on.
    case "$1" in
        INT) exit 130 ;;
        *) exit 143 ;;
    esac
}
# <<< installer deadline

if [ -z "$INSTALL_SKIP" ]; then
    run_step "install.sh --dry-run" with_deadline "$VERIFY_INSTALL_DEADLINE" bash ./install.sh --dry-run

    # The dry-run above proves almost nothing on its own, and for two days it
    # proved nothing at all: EVERY step of install.sh returns early in dry-run
    # mode after printing what it *would* do, so the paths it prints were never
    # exercised. They still said `Node/`, which the monorepo migration renamed to
    # `packages/node/` -- the installer exited 1 on its first write, and CI was
    # green over it the whole time.
    #
    # This step runs the installer for real against a throwaway copy of the tree
    # and checks the result imports. Its first real run found a second bug the
    # dry-run could never have caught: the node package did not declare structlog.
    # See specs/installer-actually-installs.md.
    # >>> installer step
    # Fails closed. install.sh pip-installs, so this step needs a package index, and
    # offline it FAILS -- there is no UNVERIFIED path. Three rounds of probes that tried
    # to tell "offline" from "broken" each reported a real install failure as
    # UNVERIFIED (specs/installer-index-probe-is-pip.md). On failure the diagnostic
    # says whether pip looked unable to reach an index; it never changes the verdict.
    # tests/test_gate_installer_fails_closed.py cuts this out by its markers.
    # shellcheck disable=SC2329  # invoked by name: run_step -> installer_step -> this
    installer_diagnostic() {
        local log="$1" seen
        printf '\n\033[31m── why the installer step FAILED (information only; the verdict is FAIL either way)\033[0m\n'
        seen="$(grep -E -i -m 3 'connection broken by|NewConnectionError|Failed to establish a new connection|ProxyError|Cannot connect to proxy|RemoteDisconnected|Connection aborted|Connection reset|BadStatusLine|Temporary failure in name resolution|nodename nor servname|Name or service not known|Network is unreachable|timed out|Could not fetch URL' "$log")"
        if [ -n "$seen" ]; then
            printf '   pip appeared unable to reach a package index:\n'
            printf '%s\n' "$seen" | cut -c1-300 | sed 's/^/     /'
        else
            printf "   nothing in the installer's output looks like a network failure\n"
        fi
        printf '   This step needs package-index access. Offline, this step FAILS; run the gate\n'
        printf '   online, or with PIP_INDEX_URL pointing at a reachable mirror.\n'
        printf "   last 20 lines of the installer's output:\n"
        tail -n 20 "$log" | sed 's/^/     /'
    }
    # shellcheck disable=SC2329  # invoked by name: run_step -> installer_step -> this
    installer_step() {
        local log rc
        log="$(mktemp 2>/dev/null || mktemp -t pi-install-log)" || return 1
        { [ -n "$log" ] && [ -f "$log" ]; } || return 1
        with_deadline "$VERIFY_INSTALL_DEADLINE" bash ./scripts/verify_install.sh 2>&1 | tee "$log"
        rc="${PIPESTATUS[0]}"
        if [ "$rc" -eq 124 ]; then
            # Not handed to installer_diagnostic: its network grep matches "timed out"
            # and would blame the index for what was a deadline.
            printf '\n\033[31m── the installer step timed out after %ss (VERIFY_INSTALL_DEADLINE); the verdict is FAIL\033[0m\n' "$VERIFY_INSTALL_DEADLINE"
            printf "   last 20 lines of the installer's output:\n"
            tail -n 20 "$log" | sed 's/^/     /'
        elif [ "$rc" -ne 0 ]; then
            installer_diagnostic "$log"
        fi
        rm -f "$log"
        return "$rc"
    }
    run_step "install.sh (real, throwaway copy)" installer_step
    # <<< installer step
fi

# --- evidence bundle -------------------------------------------------------
# Written here and NOWHERE ELSE, which is the whole basis of the split described in
# zones/README.md: producing this file requires having run the checks above, so it is
# a by-product of measuring rather than a statement anyone can compose. An agent
# cannot forge it -- .claude/hooks/block-protected-paths.py denies the write
# (including via shell redirection) and .claude/settings.json carries a `deny` rule,
# which no later scope or permission mode can override.
#
# `state_fingerprint` is what makes the evidence EXPIRE, and it is the fix for a real
# hole in the blueprint this came from: that Stop hook took the newest bundle by mtime
# and trusted it, so running the gate, editing one line, and stopping left a PASS
# standing about code that no longer existed. .claude/hooks/require-proof-stop.py
# recomputes the fingerprint instead of believing this file.
#
# zones/ is gitignored, so writing this does not perturb the fingerprint it records.
#
# The tree was read before the first check (see "the tree being measured" above).
# Read it again now: if it moved, the checks ran against more than one tree.
read_receipt "after the checks"
if [ ${#RECEIPT_ERRORS[@]} -eq 0 ] \
        && { [ "$RECEIPT_SHA" != "$SHA" ] || [ "$RECEIPT_FP" != "$FINGERPRINT" ]; }; then
    RECEIPT_ERRORS+=("the tree changed while the gate ran")
    printf '\n\033[31mthe tree changed while the gate ran:\033[0m commit %s -> %s, fingerprint %s -> %s\n' \
        "$SHA" "$RECEIPT_SHA" "$FINGERPRINT" "$RECEIPT_FP"
    printf '   no single tree passed every check; re-run without editing during the run\n'
fi
if [ ${#RECEIPT_ERRORS[@]} -gt 0 ]; then
    FAILED+=("state fingerprint")
    RECEIPT_STEPS+=("{\"step\":\"state fingerprint\",\"result\":\"FAIL\"}")
fi
VERDICT="pass"
[ ${#FAILED[@]} -gt 0 ] && VERDICT="FAIL"

mkdir -p "$REPO_ROOT/zones/verified"
{
    printf '{\n'
    printf '  "verdict": "%s",\n' "$VERDICT"
    printf '  "commit": "%s",\n' "$SHA"
    printf '  "state_fingerprint": "%s",\n' "$FINGERPRINT"
    printf '  "working_tree_dirty": %s,\n' "$DIRTY"
    printf '  "generated_at": "%s",\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    printf '  "quick_mode": %s,\n' "$([ "$QUICK" -eq 1 ] && echo true || echo false)"
    printf '  "skipped": ['
    skip_first=1
    for s in ${SKIPPED[@]+"${SKIPPED[@]}"}; do
        [ $skip_first -eq 0 ] && printf ', '
        printf '"%s"' "$s"
        skip_first=0
    done
    printf '],\n'
    printf '  "steps": [\n'
    local_first=1
    for s in "${RECEIPT_STEPS[@]}"; do
        [ $local_first -eq 0 ] && printf ',\n'
        printf '    %s' "$s"
        local_first=0
    done
    printf '\n  ]\n}\n'
} > "$REPO_ROOT/zones/verified/latest.verified.json"

# --- summary ---------------------------------------------------------------
printf '\n\033[1m────────────────────────────────────────\033[0m\n'
if [ ${#FAILED[@]} -eq 0 ]; then
    print_pass_summary "$SHA" "$DIRTY"
    exit 0
fi
print_fail_summary
exit 1
