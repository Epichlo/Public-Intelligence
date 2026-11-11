#!/usr/bin/env bash
# ==============================================================================
# Public Intelligence - one-command host bootstrap
# ==============================================================================
# Fetch the project and start a host node in a single line:
#
#   read -rs -p 'Fleet token: ' NETWORK_AUTH_TOKEN; echo; export NETWORK_AUTH_TOKEN
#   read -rs -p 'Invite code: ' INVITE_CODE; echo; export INVITE_CODE
#   curl -fsSL https://raw.githubusercontent.com/Epichlo/Public-Intelligence/main/scripts/bootstrap.sh \
#     | bash -s -- --scheduler-url https://scheduler.example
#
# The secrets travel in the environment, which install.sh reads: an argument is shown
# by `ps` to every user on the host and kept in shell history (M-fc7ff2b4c2).
#
# Everything after `bash -s --` is forwarded to install.sh (see `install.sh --help`),
# except that the fleet token and invite code flags, if given anyway, are moved into
# the environment first. This clones (or updates) the repo and runs
# `install.sh --start`, so the one line ends with a RUNNING node rather than just files.
#
# curl|bash runs remote code. This script embeds no secrets and writes none -- it runs
# the repository's own install.sh. Read it at the URL first if you prefer, or clone the
# repo and run `./install.sh --start` yourself; the two paths are equivalent.
# ==============================================================================
set -euo pipefail

# Overridable so the same script serves a real install and a hermetic test (the gate
# points PI_REPO at a local git origin and PI_BRANCH at the branch under test).
PI_REPO="${PI_REPO:-https://github.com/Epichlo/Public-Intelligence.git}"
PI_BRANCH="${PI_BRANCH:-main}"
PI_DIR="${PI_DIR:-${HOME}/public-intelligence}"

log() { printf '\033[0;34m[bootstrap]\033[0m %s\n' "$1"; }
die() {
    printf '\033[0;31m[bootstrap] %s\033[0m\n' "$1" >&2
    exit 1
}

command -v git >/dev/null 2>&1 || die "git is required but was not found on PATH."

# Secret flags leave the argument list here and reach install.sh as the environment
# variables it already reads, so they are not in the process list for the length of
# the install (M-f1c4ebc262). Every other argument is forwarded unchanged and in order.
FORWARD=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --fleet-token | --network-auth-token | --invite-code)
            [[ $# -ge 2 ]] || die "$1 needs a value."
            if [[ "$1" == --invite-code ]]; then INVITE_CODE="$2"; else NETWORK_AUTH_TOKEN="$2"; fi
            shift 2
            ;;
        --fleet-token=* | --network-auth-token=*)
            NETWORK_AUTH_TOKEN="${1#*=}"
            shift
            ;;
        --invite-code=*)
            INVITE_CODE="${1#*=}"
            shift
            ;;
        *)
            FORWARD+=("$1")
            shift
            ;;
    esac
done
if [[ -n "${NETWORK_AUTH_TOKEN+set}" ]]; then export NETWORK_AUTH_TOKEN; fi
if [[ -n "${INVITE_CODE+set}" ]]; then export INVITE_CODE; fi

# Reduce a repository URL to host/path so the https, scp-style SSH and ssh:// spellings
# of one repository compare equal: scheme, user@, :port, a trailing / and .git go, and
# the host is lowercased. A local directory becomes file:<physical path>.
normalise_repo_url() {
    local url="$1" host path
    if [[ -d "${url}" ]]; then
        printf 'file:%s\n' "$(cd "${url}" && pwd -P)"
        return
    fi
    if [[ "${url}" == file://* ]]; then
        path="${url#file://}"
        [[ -d "${path}" ]] && path="$(cd "${path}" && pwd -P)"
        printf 'file:%s\n' "${path%/}"
        return
    fi
    if [[ "${url}" == *://* ]]; then
        url="${url#*://}"
    elif [[ "${url}" =~ ^[^/]+: ]]; then
        # scp-like user@host:owner/repo
        url="${url%%:*}/${url#*:}"
    fi
    url="${url#*@}"
    host="${url%%/*}"
    path="${url#*/}"
    host="${host%%:*}"
    path="${path%/}"
    path="${path%.git}"
    printf '%s/%s\n' "$(printf '%s' "${host}" | tr '[:upper:]' '[:lower:]')" "${path}"
}

if [[ -d "${PI_DIR}/.git" ]]; then
    # Re-running the one-liner updates in place rather than failing on a full directory.
    log "Updating existing checkout at ${PI_DIR}..."
    # Pulling PI_BRANCH into whatever is checked out merged a changed PI_BRANCH into
    # the old branch, and the installer then ran a tree that is neither
    # (M-a9fc4c0613). Refuse rather than guess which one the caller meant.
    CURRENT_BRANCH="$(git -C "${PI_DIR}" rev-parse --abbrev-ref HEAD)"
    if [[ "${CURRENT_BRANCH}" != "${PI_BRANCH}" ]]; then
        die "${PI_DIR} has ${CURRENT_BRANCH} checked out, not ${PI_BRANCH}. Check out ${PI_BRANCH} there, or set PI_DIR to another path."
    fi
    # The pull goes to this checkout's own origin, so an origin that is not PI_REPO
    # would install code the caller did not ask for (M-5aa91ea4da). Compared after
    # normalising, because an SSH clone of the default HTTPS repo is the same repo.
    # The raw config value is read, not `remote get-url`, which applies insteadOf.
    CURRENT_ORIGIN="$(git -C "${PI_DIR}" config --get remote.origin.url || true)"
    if [[ "$(normalise_repo_url "${CURRENT_ORIGIN}")" != "$(normalise_repo_url "${PI_REPO}")" ]]; then
        die "${PI_DIR} tracks origin ${CURRENT_ORIGIN:-<none>}, not ${PI_REPO}. Set PI_REPO to match, or set PI_DIR to another path."
    fi
    git -C "${PI_DIR}" pull --ff-only origin "${PI_BRANCH}"
elif [[ -e "${PI_DIR}" ]]; then
    die "${PI_DIR} exists but is not a git checkout. Move it, or set PI_DIR to another path."
else
    log "Cloning ${PI_REPO} (${PI_BRANCH}) into ${PI_DIR}..."
    # A bare local path would take git's hardlink fast path: `--depth 1` is
    # silently ignored (full history on a one-liner that asked to be shallow)
    # and, on git 2.54 / macOS, the checkout raced its own object maintenance
    # and died with "unable to read tree". `file://` forces the real transport
    # -- exactly what git's own warning prescribes -- and is what the gate
    # exercises, so the remote path stays byte-identical in behaviour.
    # Absolute first: `file://` + a relative path made git read its first segment
    # as the URL's host (M-87e7ce702e).
    if [[ -d "${PI_REPO}" ]]; then
        PI_REPO="file://$(cd "${PI_REPO}" && pwd -P)"
    fi
    git clone --depth 1 --branch "${PI_BRANCH}" "${PI_REPO}" "${PI_DIR}"
fi

INSTALL="${PI_DIR}/install.sh"
[[ -f "${INSTALL}" ]] || die "install.sh not found at ${INSTALL} after fetch."

log "Running the installer and starting the node..."
# --start makes the installer leave a running daemon; "${FORWARD[@]}" is the flags the
# caller passed after `bash -s --` (minus the secrets, which are in the environment), so
# --scheduler-url and the rest reach it.
exec bash "${INSTALL}" --start ${FORWARD[@]+"${FORWARD[@]}"}
