#!/usr/bin/env bash
# ==============================================================================
# Public Intelligence - One-Click Host Node Installer & Hardware Auto-Discovery
# ==============================================================================
set -e

# Color output definitions
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
MAGENTA='\033[0;35m'
NC='\033[0m' # No Color

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$SCRIPT_DIR"

DRY_RUN=false
FORCE=false
SKIP_DOCKER=false
CREDENTIAL_ADDED=false
SKIP_VENV=false
# --start turns this from a one-command INSTALLER into one-command HOSTING: after a
# successful install it launches the node daemon. Opt-in, never the default, so a plain
# `./install.sh` behaves exactly as it always has. bootstrap.sh (the curl|bash on-ramp)
# passes it.
START_NODE=false

# Network defaults. This project operates NO network: bootstrap.public-intelligence.net
# is NXDOMAIN and the hosted Scheduler does not answer, yet both were written into
# every .env this script generated -- so the happy path produced a node that connected
# to nothing, slowly. See docs/decisions/D6-is-there-a-network.md and ROADMAP C1.
#
# localhost:8000 is the Scheduler's port. The node's own default used to be
# localhost:8080, which is the NODE's port, so an unconfigured node pointed at itself.
#
# No bootstrap router by default means Zenoh scouts the local network, which is right
# for machines on one LAN. Reaching another network is now an explicit
# --bootstrap-router, because it always was a decision and used to be a hidden one.
# Whether the caller chose a URL (flag or environment). Only a chosen one may
# replace the URL an existing install already has (M-85e357fd15).
SCHEDULER_URL_GIVEN=false
[[ -n "${SCHEDULER_URL:-}" ]] && SCHEDULER_URL_GIVEN=true
SCHEDULER_URL="${SCHEDULER_URL:-http://localhost:8000}"
BOOTSTRAP_ROUTERS=()

# Hosts that installers before D6 wrote as DEFAULTS and that this project does not
# operate. Never written: matched only so that a re-run replaces such a value in an
# existing .env instead of keeping it forever (re-runs keep the URL and routers).
KNOWN_DEAD_HOSTS=("public-intelligence.net" "scheduler-publicintelligence.onrender.com")

# True when $1 names a KNOWN_DEAD_HOSTS host (or a subdomain of one) as a host, not
# as a substring of someone else's name.
names_a_dead_host() {
    local value="$1" host re
    for host in "${KNOWN_DEAD_HOSTS[@]}"; do
        re='(^|[/.@"])'"${host//./[.]}"'([:/"]|$)'
        [[ "$value" =~ $re ]] && return 0
    done
    return 1
}

# The router list $1 with every entry naming a KNOWN_DEAD_HOSTS host removed, as
# JSON. An operator's own router beside a dead one is kept: a mixed list used to be
# replaced by [] as a whole. A value that is not a flat list of quoted strings gives
# [] -- it named a dead host, and nothing in it can be kept with confidence.
# Twin of install.ps1 Remove-DeadRouters.
without_dead_routers() {
    local value="$1" inner item kept=""
    local list_re='^\[(.*)\]$' item_re='^"[^"\\]*"$'
    local -a items=()
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    if [[ ! "$value" =~ $list_re ]]; then
        echo "[]"
        return 0
    fi
    inner="${BASH_REMATCH[1]}"
    IFS=',' read -r -a items <<< "$inner"
    for item in "${items[@]+"${items[@]}"}"; do
        item="${item#"${item%%[![:space:]]*}"}"
        item="${item%"${item##*[![:space:]]}"}"
        [[ -z "$item" ]] && continue
        if [[ ! "$item" =~ $item_re ]]; then
            echo "[]"
            return 0
        fi
        names_a_dead_host "$item" && continue
        [[ -n "$kept" ]] && kept+=","
        kept+="$item"
    done
    echo "[${kept}]"
}

# The value of KEY in an env file, or nothing.
env_value() {
    grep -m1 "^$1=" "$2" 2>/dev/null | cut -d= -f2- || true
}
# Empty is valid: a Scheduler that has issued no invite codes registers anyone, which
# is every existing deployment. One that has issued any answers 403 without this.
INVITE_CODE="${INVITE_CODE:-}"
# The operator's FLEET credential, which is a different thing from the per-install
# token generated below. `/nodes/register` is guarded by `verify_auth_token`, which
# compares this header against the Scheduler's own token -- so a randomly generated
# value can never satisfy it, and a host installed the documented way loops on 401
# forever. That was observed on a real second machine before this flag existed.
#
# Written to NODE_FLEET_TOKEN, its own key. It briefly overwrote the generated
# per-install token instead, which made every node on a fleet share one credential
# -- decision D9 separated them.
#
# Empty is fine against a Scheduler that sets no fleet token; the node then falls
# back to sending its own credential for admission too, which is what it always did.
NETWORK_AUTH_TOKEN="${NETWORK_AUTH_TOKEN:-}"

log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[OK]${NC} $1"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

log_dry_run() {
    echo -e "${MAGENTA}[DRY-RUN]${NC} $1"
}

usage() {
    echo "Public Intelligence One-Click Host Node Installer"
    echo ""
    echo "Usage: $0 [options]"
    echo ""
    echo "Options:"
    echo "  --dry-run       Simulate installation, hardware discovery, and configuration without making changes"
    echo "  --force         Force overwrite existing .env configuration and virtual environment"
    echo "  --scheduler-url URL"
    echo "                  Scheduler to register with. Default: http://localhost:8000"
    echo "                  (this project operates no network -- see docs/decisions/D6)"
    echo "  --invite-code CODE"
    echo "                  Invite code from the operator (scripts/mint_invite.py)."
    echo "                  Required by a Scheduler that has issued any; see docs/decisions/D4."
    echo "  --fleet-token TOKEN   (alias: --network-auth-token)"
    echo "                  The operator's shared ADMISSION secret. Registration is"
    echo "                  checked against it, so a host without it is refused by any"
    echo "                  Scheduler that sets one -- the symptom is a 401 loop."
    echo "                  It does NOT become this host's credential: that one is"
    echo "                  generated per install and stays private. See docs/decisions/D9."
    echo "  --bootstrap-router ADDR"
    echo "                  Zenoh router to dial, e.g. tcp/10.0.0.5:7447. Repeatable."
    echo "                  Default: none, meaning scout the local network only."
    echo "  --skip-docker   Skip Docker daemon connectivity requirement check"
    echo "  --skip-venv     Skip Python virtual environment creation"
    echo "  --start         Launch the node daemon after a successful install, so the"
    echo "                  install command leaves a RUNNING node. Off by default."
    echo "  -h, --help      Display this help message"
    # 0 for --help; the unknown-option path passes 2, which used to exit 0 here and
    # report a typo'd flag as success (M-ccb97355cf).
    exit "${1:-0}"
}

# Parse command-line flags
# A value flag given last made `shift 2` fail, and one followed by another flag
# swallowed that flag as its value (M-85850dead9).
need_value() {
    if [[ $# -lt 2 || -z "$2" || "$2" == --* ]]; then
        log_error "$1 needs a value."
        usage 2
    fi
}
SECRET_FLAGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        --force)
            FORCE=true
            shift
            ;;
        --scheduler-url)
            need_value "$@"
            SCHEDULER_URL="$2"
            SCHEDULER_URL_GIVEN=true
            shift 2
            ;;
        --invite-code)
            need_value "$@"
            INVITE_CODE="$2"
            SECRET_FLAGS+=("$1")
            shift 2
            ;;
        --fleet-token|--network-auth-token)
            # Two spellings, one variable. `--fleet-token` is the accurate name since
            # D9; `--network-auth-token` is kept because it is what the flag was
            # called when it shipped and what any written-down command line says.
            # Both mean the OPERATOR's admission secret -- neither one sets this
            # host's own credential, which is always generated.
            need_value "$@"
            NETWORK_AUTH_TOKEN="$2"
            SECRET_FLAGS+=("$1")
            shift 2
            ;;
        --bootstrap-router)
            need_value "$@"
            BOOTSTRAP_ROUTERS+=("$2")
            shift 2
            ;;
        --skip-docker)
            SKIP_DOCKER=true
            shift
            ;;
        --skip-venv)
            SKIP_VENV=true
            shift
            ;;
        --start)
            START_NODE=true
            shift
            ;;
        -h|--help)
            usage
            ;;
        *)
            log_error "Unknown option: $1"
            usage 2
            ;;
    esac
done

# Still accepted, because written-down command lines use them, but an argument is
# shown by `ps` to every user on the host and kept in shell history (M-79cdf85a40).
# The environment form has always worked and is what bootstrap.sh now passes.
if [[ ${#SECRET_FLAGS[@]} -gt 0 ]]; then
    log_warn "${SECRET_FLAGS[*]} put a secret on the command line, where the process list and shell history can show it."
    log_warn "Prefer the environment: read -rs NETWORK_AUTH_TOKEN; read -rs INVITE_CODE; export NETWORK_AUTH_TOKEN INVITE_CODE"
fi

echo -e "${BLUE}"
echo "=============================================================================="
echo "          Public Intelligence Decentralized Compute Node Installer            "
echo "=============================================================================="
echo -e "${NC}"

if [[ "$DRY_RUN" == "true" ]]; then
    log_dry_run "Executing installer in DRY-RUN mode. System state will NOT be modified."
fi

# ------------------------------------------------------------------------------
# 1. Multi-Platform Hardware Auto-Discovery
# ------------------------------------------------------------------------------
# Run a probe with a deadline. timeout(1) is not on stock macOS. nvidia-smi hangs on a
# wedged driver and `docker info` on a daemon that accepts but never answers, and
# either hung the installer for good (M-ca010adc67, M-72e8bfbaf4).
PROBE_TIMEOUT_SECONDS="${PI_PROBE_TIMEOUT_SECONDS:-15}"
run_with_timeout() {
    "$@" &
    local pid=$! rc=0
    ( sleep "$PROBE_TIMEOUT_SECONDS"; kill -9 "$pid" 2>/dev/null ) >/dev/null 2>&1 &
    local watcher=$!
    wait "$pid" || rc=$?
    kill "$watcher" 2>/dev/null || true
    wait "$watcher" 2>/dev/null || true
    return "$rc"
}

detect_hardware() {
    log_info "Detecting host system hardware capabilities..."

    OS_TYPE="$(uname -s)"
    ARCH="$(uname -m)"

    CPU_CORES=0
    TOTAL_RAM_BYTES=0
    GPU_NAME="None"
    GPU_VENDOR="None"
    VRAM_BYTES=0

    # CPU Core Count
    if command -v nproc >/dev/null 2>&1; then
        CPU_CORES=$(nproc)
    elif [[ "$OS_TYPE" == "Darwin" ]]; then
        CPU_CORES=$(sysctl -n hw.ncpu 2>/dev/null || sysctl -n hw.logicalcpu 2>/dev/null || echo 1)
    else
        CPU_CORES=$(grep -c '^processor' /proc/cpuinfo 2>/dev/null || echo 1)
    fi

    # Total System RAM
    if [[ "$OS_TYPE" == "Darwin" ]]; then
        TOTAL_RAM_BYTES=$(sysctl -n hw.memsize 2>/dev/null || echo 0)
    elif [[ -f /proc/meminfo ]]; then
        local mem_kb
        mem_kb=$(grep MemTotal /proc/meminfo 2>/dev/null | awk '{print $2}' || echo 0)
        TOTAL_RAM_BYTES=$((mem_kb * 1024))
    fi

    TOTAL_RAM_GB=$(awk "BEGIN {printf \"%.2f\", ${TOTAL_RAM_BYTES}/1073741824}")

    # Multi-vendor GPU Discovery (NVIDIA -> Apple Silicon -> AMD ROCm -> CPU fallback)
    if command -v nvidia-smi >/dev/null 2>&1; then
        log_info "NVIDIA GPU detected via nvidia-smi utility."
        GPU_VENDOR="NVIDIA"
        local nv_info
        nv_info=$(run_with_timeout nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits 2>/dev/null | head -n 1 || true)
        if [[ -n "$nv_info" ]]; then
            GPU_NAME=$(echo "$nv_info" | cut -d',' -f1 | xargs)
            local vram_mb
            vram_mb=$(echo "$nv_info" | cut -d',' -f2 | xargs)
            if [[ "$vram_mb" =~ ^[0-9]+$ ]]; then
                VRAM_BYTES=$((vram_mb * 1024 * 1024))
            fi
        else
            GPU_NAME="NVIDIA Accelerator"
        fi
    elif [[ "$OS_TYPE" == "Darwin" ]]; then
        log_info "Apple Silicon / macOS Metal GPU architecture detected."
        GPU_VENDOR="Apple"
        local chip_name
        chip_name=$(sysctl -n machdep.cpu.brand_string 2>/dev/null || echo "")
        if [[ -z "$chip_name" ]] && command -v system_profiler >/dev/null 2>&1; then
            chip_name=$(system_profiler SPDisplaysDataType 2>/dev/null | grep "Chipset Model" | head -n1 | cut -d':' -f2 | xargs || echo "")
        fi
        if [[ -n "$chip_name" ]]; then
            GPU_NAME="$chip_name"
        else
            GPU_NAME="Apple Silicon (Metal Unified Memory)"
        fi
        # Unified Memory functions as shared VRAM on Apple Silicon
        VRAM_BYTES=$TOTAL_RAM_BYTES
    elif command -v rocm-smi >/dev/null 2>&1; then
        log_info "AMD ROCm GPU detected via rocm-smi utility."
        GPU_VENDOR="AMD"
        GPU_NAME="AMD ROCm GPU"
        local rocm_vram
        rocm_vram=$(rocm-smi --showmeminfo vram 2>/dev/null | grep -i total | awk '{print $NF}' | head -n1 || echo 0)
        if [[ "$rocm_vram" =~ ^[0-9]+$ ]]; then
            VRAM_BYTES=$rocm_vram
        fi
    else
        log_info "No discrete GPU acceleration tool detected. Host defaulting to CPU backend."
        GPU_VENDOR="CPU"
        GPU_NAME="CPU Host (${CPU_CORES} logical threads)"
        VRAM_BYTES=0
    fi

    VRAM_GB=$(awk "BEGIN {printf \"%.2f\", ${VRAM_BYTES}/1073741824}")

    log_success "Hardware Auto-Discovery Results:"
    log_success "  - Operating System  : ${OS_TYPE} (${ARCH})"
    log_success "  - CPU Logical Cores : ${CPU_CORES} cores"
    log_success "  - Host System RAM   : ${TOTAL_RAM_GB} GB"
    log_success "  - GPU Vendor / Model: ${GPU_VENDOR} (${GPU_NAME})"
    log_success "  - Dedicated/VRAM    : ${VRAM_GB} GB"
}

# ------------------------------------------------------------------------------
# 2. Prerequisites Verification
# ------------------------------------------------------------------------------
check_prerequisites() {
    log_info "Verifying system prerequisites..."

    # Python >= 3.11 Check: the node package declares requires-python >=3.11
    if ! command -v python3 >/dev/null 2>&1; then
        log_error "Python 3 is not installed or not in PATH. Python >= 3.11 is required."
        exit 1
    fi

    PY_VER=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
    PY_MAJOR=$(echo "$PY_VER" | cut -d'.' -f1)
    PY_MINOR=$(echo "$PY_VER" | cut -d'.' -f2)

    if [[ "$PY_MAJOR" -lt 3 ]] || { [[ "$PY_MAJOR" -eq 3 ]] && [[ "$PY_MINOR" -lt 11 ]]; }; then
        log_error "Python version ${PY_VER} found. Public Intelligence requires Python >= 3.11."
        exit 1
    fi
    log_success "Python version ${PY_VER} verified."

    # Git Check
    if ! command -v git >/dev/null 2>&1; then
        log_error "Git is not installed. Git is required for sandbox worktree isolation."
        exit 1
    fi
    log_success "Git version $(git --version | awk '{print $3}') verified."

    # Docker Daemon Check
    if [[ "$SKIP_DOCKER" == "true" ]]; then
        log_warn "Skipping Docker daemon verification (--skip-docker specified)."
    else
        if ! command -v docker >/dev/null 2>&1; then
            log_warn "Docker binary not found. Docker sandbox container runtime will be disabled."
        elif ! run_with_timeout docker info >/dev/null 2>&1; then
            log_warn "Docker daemon is not accessible. Docker sandbox container runtime will be disabled."
        else
            log_success "Docker daemon accessibility verified."
        fi
    fi
}

# ------------------------------------------------------------------------------
# 3. P2P WAN Environment Configuration
# ------------------------------------------------------------------------------
# Replace KEY's line in FILE with KEY=VALUE, taking VALUE literally. sed's
# replacement text interprets '&', '\' and its own delimiter, so a fleet token or URL
# containing them was corrupted, or broke the expression and left the old value in
# place while the installer reported success (M-dd9fd4fdea). Written back with `cat`
# rather than `mv`, so the file keeps its mode (600: it holds credentials).
# An env file written before this installer created them 0600 may be wider. Narrow
# it, and say so when that fails rather than `|| true` it away: the tokens in it are
# then readable by whoever can read the file.
restrict_secret_file() {
    chmod 600 "$1" 2>/dev/null || log_warn "Could not chmod 600 $1 -- check who can read it; it holds credentials."
}

set_env_line() {
    local key="$1" value="$2" file="$3"
    KEY="$key" VALUE="$value" awk '
        index($0, ENVIRON["KEY"] "=") == 1 { print ENVIRON["KEY"] "=" ENVIRON["VALUE"]; next }
        { print }
    ' "$file" > "${file}.tmp"
    cat "${file}.tmp" > "$file"
    rm -f "${file}.tmp"
}

configure_environment() {
    log_info "Configuring P2P WAN Node Environment..."

    local ENV_FILE="${PROJECT_ROOT}/packages/node/.env"
    local HOSTNAME_RAW
    HOSTNAME_RAW=$(hostname 2>/dev/null | tr -cd 'a-zA-Z0-9' | tr '[:upper:]' '[:lower:]' || echo "host")
    if [[ -z "$HOSTNAME_RAW" ]]; then
        HOSTNAME_RAW="host"
    fi
    # The Scheduler refuses an id over 128 characters; "node-host-" is 10 of them.
    HOSTNAME_RAW="${HOSTNAME_RAW:0:118}"

    local NODE_ID_VAL="node-host-${HOSTNAME_RAW}"

    # Per-install credential for the node's control API. The node binds 0.0.0.0,
    # so without this every machine on the LAN could stop the node or spend its
    # GPU. The API fails closed: no token means it serves nothing.
    # Not `local`: configure_website_environment writes the same value into the
    # dashboard's .env.local, which is the whole point of ROADMAP 3.5. Two files
    # holding one secret is only safe if one process writes both.
    AUTH_TOKEN_VAL=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' 2>/dev/null || echo "")
    if [[ -z "$AUTH_TOKEN_VAL" ]]; then
        AUTH_TOKEN_VAL=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
    fi

    # Decision D9. The operator's fleet token no longer REPLACES the generated one --
    # it is written alongside it as NODE_FLEET_TOKEN. Overwriting was the shape this
    # had for exactly one day, and it handed the Scheduler the fleet secret to store
    # as this host's own credential, which is the hole D9 exists to close: every node
    # holding the same key can forge mesh messages as every other.
    #
    # It also wrote the fleet secret into the dashboard's .env.local, because
    # configure_website_environment copies AUTH_TOKEN_VAL. Leaving AUTH_TOKEN_VAL as
    # the generated value fixes that too.
    if [[ -n "$NETWORK_AUTH_TOKEN" ]]; then
        log_info "Using the operator-supplied fleet token for admission (NODE_FLEET_TOKEN)."
        log_info "This host keeps its own generated NODE_NETWORK_AUTH_TOKEN. See docs/decisions/D9."
    fi

    # Computed BEFORE the dry-run branch on purpose. These used to be computed after
    # it, so `--dry-run` printed NODE_SCHEDULER_URL=http://localhost:8080 while the
    # real run wrote https://scheduler-publicintelligence.onrender.com -- two answers
    # from one function, and the dry-run is the one the gate checked.
    # Ratcheted by tests/test_installer_defaults.py.
    local SCHEDULER_URL_VAL="$SCHEDULER_URL"
    local BOOTSTRAP_ROUTERS_JSON="[]"
    if [[ ${#BOOTSTRAP_ROUTERS[@]} -gt 0 ]]; then
        local joined=""
        local r
        for r in "${BOOTSTRAP_ROUTERS[@]}"; do
            [[ -n "$joined" ]] && joined+=","
            joined+="\"$r\""
        done
        BOOTSTRAP_ROUTERS_JSON="[$joined]"
    fi

    if [[ "$DRY_RUN" == "true" ]]; then
        if [[ -f "$ENV_FILE" ]] && [[ "$FORCE" != "true" ]]; then
            # The real run keeps an existing file and changes only what was passed;
            # printing a fresh file here described a run that would not happen.
            log_dry_run "Would keep ${ENV_FILE} (exists; --force rewrites it) and:"
            if [[ "$SCHEDULER_URL_GIVEN" == "true" ]]; then
                log_dry_run "  set NODE_SCHEDULER_URL=${SCHEDULER_URL_VAL}"
            elif names_a_dead_host "$(env_value NODE_SCHEDULER_URL "$ENV_FILE")"; then
                log_dry_run "  replace its NODE_SCHEDULER_URL (a pre-D6 default nobody operates) with ${SCHEDULER_URL_VAL}"
            else
                log_dry_run "  keep its NODE_SCHEDULER_URL (no --scheduler-url given)"
            fi
            log_dry_run "  keep its NODE_NETWORK_AUTH_TOKEN (add one if it has none)"
            [[ -n "$NETWORK_AUTH_TOKEN" ]] && log_dry_run "  set NODE_FLEET_TOKEN=<the --fleet-token you passed>"
            [[ -n "$INVITE_CODE" ]] && log_dry_run "  set NODE_INVITE_CODE=${INVITE_CODE}"
            if [[ ${#BOOTSTRAP_ROUTERS[@]} -gt 0 ]]; then
                log_dry_run "  set NODE_BOOTSTRAP_ROUTERS=${BOOTSTRAP_ROUTERS_JSON}"
            elif names_a_dead_host "$(env_value NODE_BOOTSTRAP_ROUTERS "$ENV_FILE")"; then
                log_dry_run "  replace its NODE_BOOTSTRAP_ROUTERS (a pre-D6 default nobody operates) with $(without_dead_routers "$(env_value NODE_BOOTSTRAP_ROUTERS "$ENV_FILE")")"
            fi
            return 0
        fi
        log_dry_run "Would configure ${ENV_FILE} with:"
        log_dry_run "  NODE_ID=${NODE_ID_VAL}"
        log_dry_run "  NODE_HOST=0.0.0.0"
        log_dry_run "  NODE_PORT=8080"
        log_dry_run "  NODE_SCHEDULER_URL=${SCHEDULER_URL_VAL}"
        log_dry_run "  NODE_OLLAMA_HOST=http://localhost:11434"
        log_dry_run "  NODE_BOOTSTRAP_ROUTERS=${BOOTSTRAP_ROUTERS_JSON}"
        log_dry_run "  NODE_ZENOH_GOSSIP_SCOUTING=true"
        log_dry_run "  NODE_ZENOH_MULTICAST_SCOUTING=true"
        # Always the generated one since D9 -- the supplied fleet token goes to its
        # own key below. This branch previously had to say which of two values it
        # would write, because --network-auth-token overwrote this one; hardcoding
        # "generated per install" then would have been ROADMAP C1's defect exactly,
        # on the same script. The dry-run is a gate step, and a gate step that prints
        # a lie verifies a lie.
        log_dry_run "  NODE_NETWORK_AUTH_TOKEN=<64-char random hex, generated per install>"
        # Spelled out as if/else rather than `${VAR:+a}${VAR:-b}`, which looks like a
        # ternary and is not: when VAR is set, `:-` expands to VAR's VALUE, so that
        # form printed the description AND the operator's fleet secret to stdout.
        # Never seen, because the gate's dry-run runs with no token set.
        if [[ -n "$NETWORK_AUTH_TOKEN" ]]; then
            log_dry_run "  NODE_FLEET_TOKEN=<the --fleet-token you passed>"
        else
            log_dry_run "  NODE_FLEET_TOKEN=<unset -- ok unless the Scheduler sets one>"
        fi
        log_dry_run "  NODE_INVITE_CODE=${INVITE_CODE:-<unset -- ok unless the Scheduler enforces invites>}"
        return 0
    fi


    if [[ ! -f "$ENV_FILE" ]] || [[ "$FORCE" == "true" ]]; then
        # Born 0600 (umask 077, in a subshell so nothing else inherits it), and removed
        # first so --force does not keep an old file's wider mode. Writing with the
        # caller's umask and chmod'ing afterwards left the tokens world-readable in
        # between, and for good where chmod fails (M-033a3339fc).
        (
        umask 077
        rm -f "$ENV_FILE"
        cat <<EOF > "$ENV_FILE"
# Auto-generated by install.sh on $(date -u +"%Y-%m-%dT%H:%M:%SZ")
NODE_ID=${NODE_ID_VAL}
NODE_HOSTNAME=localhost
NODE_HOST=0.0.0.0
NODE_PORT=8080
NODE_SCHEDULER_URL=${SCHEDULER_URL_VAL}
NODE_OLLAMA_HOST=http://localhost:11434
NODE_BOOTSTRAP_ROUTERS=${BOOTSTRAP_ROUTERS_JSON}
NODE_ZENOH_GOSSIP_SCOUTING=true
NODE_ZENOH_MULTICAST_SCOUTING=true
NODE_NETWORK_AUTH_TOKEN=${AUTH_TOKEN_VAL}
NODE_FLEET_TOKEN=${NETWORK_AUTH_TOKEN}
NODE_INVITE_CODE=${INVITE_CODE}
EOF
        )
        restrict_secret_file "$ENV_FILE"
        log_success "Created ${ENV_FILE} with P2P WAN endpoints."
        log_success "Generated NODE_NETWORK_AUTH_TOKEN for the local control API."
    else
        # Re-running without --scheduler-url used to reset the URL to the default
        # (M-85e357fd15): only a URL the caller chose replaces the existing one.
        if [[ "$SCHEDULER_URL_GIVEN" == "true" ]] || ! grep -q "^NODE_SCHEDULER_URL=" "$ENV_FILE"; then
            if grep -q "^NODE_SCHEDULER_URL=" "$ENV_FILE"; then
                set_env_line NODE_SCHEDULER_URL "$SCHEDULER_URL_VAL" "$ENV_FILE"
            else
                echo "NODE_SCHEDULER_URL=${SCHEDULER_URL_VAL}" >> "$ENV_FILE"
            fi
            log_success "Updated NODE_SCHEDULER_URL=${SCHEDULER_URL_VAL} in ${ENV_FILE}."
        elif names_a_dead_host "$(env_value NODE_SCHEDULER_URL "$ENV_FILE")"; then
            # A value an old installer chose, pointing at a host nobody runs (D6):
            # keeping it would leave this node connecting to nothing, quietly.
            log_warn "NODE_SCHEDULER_URL=$(env_value NODE_SCHEDULER_URL "$ENV_FILE") is a pre-D6 default that no one operates; replaced with ${SCHEDULER_URL_VAL} (pass --scheduler-url to choose another)."
            set_env_line NODE_SCHEDULER_URL "$SCHEDULER_URL_VAL" "$ENV_FILE"
        else
            log_info "Kept NODE_SCHEDULER_URL in ${ENV_FILE} (pass --scheduler-url to change it)."
        fi

        # An invite code or bootstrap routers given on a re-run were dropped
        # without a word, though the dry-run said they would be written (M-0ca81790ba).
        if [[ -n "$INVITE_CODE" ]]; then
            if grep -q "^NODE_INVITE_CODE=" "$ENV_FILE"; then
                set_env_line NODE_INVITE_CODE "$INVITE_CODE" "$ENV_FILE"
            else
                echo "NODE_INVITE_CODE=${INVITE_CODE}" >> "$ENV_FILE"
            fi
            log_success "Set NODE_INVITE_CODE in ${ENV_FILE}."
        fi
        if [[ ${#BOOTSTRAP_ROUTERS[@]} -gt 0 ]]; then
            if grep -q "^NODE_BOOTSTRAP_ROUTERS=" "$ENV_FILE"; then
                set_env_line NODE_BOOTSTRAP_ROUTERS "$BOOTSTRAP_ROUTERS_JSON" "$ENV_FILE"
            else
                echo "NODE_BOOTSTRAP_ROUTERS=${BOOTSTRAP_ROUTERS_JSON}" >> "$ENV_FILE"
            fi
            log_success "Set NODE_BOOTSTRAP_ROUTERS=${BOOTSTRAP_ROUTERS_JSON} in ${ENV_FILE}."
        elif names_a_dead_host "$(env_value NODE_BOOTSTRAP_ROUTERS "$ENV_FILE")"; then
            local old_routers kept_routers
            old_routers=$(env_value NODE_BOOTSTRAP_ROUTERS "$ENV_FILE")
            kept_routers=$(without_dead_routers "$old_routers")
            log_warn "NODE_BOOTSTRAP_ROUTERS=${old_routers} names a pre-D6 router no one operates; replaced with ${kept_routers} (only the dead entries dropped; [] is multicast scouting; pass --bootstrap-router to choose one)."
            set_env_line NODE_BOOTSTRAP_ROUTERS "$kept_routers" "$ENV_FILE"
        fi

        # Upgrade path: installs predating the control-API credential have no
        # token, and the API fails closed, so add one rather than leave the node
        # unreachable after upgrade.
        if ! grep -q "^NODE_NETWORK_AUTH_TOKEN=" "$ENV_FILE"; then
            echo "NODE_NETWORK_AUTH_TOKEN=${AUTH_TOKEN_VAL}" >> "$ENV_FILE"
            restrict_secret_file "$ENV_FILE"
            CREDENTIAL_ADDED=true
            log_success "Added NODE_NETWORK_AUTH_TOKEN to ${ENV_FILE} (control API now requires it)."
        else
            # The node keeps its existing credential, so the dashboard must get that
            # one, not the fresh value generated above (M-2a2eb5d5f5).
            AUTH_TOKEN_VAL=$(grep -m1 "^NODE_NETWORK_AUTH_TOKEN=" "$ENV_FILE" | cut -d= -f2-)
        fi

        # Upgrade path for D9: a host installed before the split has no fleet token
        # line. Rewritten rather than appended when one is supplied, because a
        # rotated fleet secret is the ordinary reason to re-run the installer, and
        # appending a second NODE_FLEET_TOKEN= would leave the stale one winning or
        # losing depending on parse order.
        if [[ -n "$NETWORK_AUTH_TOKEN" ]]; then
            if grep -q "^NODE_FLEET_TOKEN=" "$ENV_FILE"; then
                set_env_line NODE_FLEET_TOKEN "$NETWORK_AUTH_TOKEN" "$ENV_FILE"
            else
                echo "NODE_FLEET_TOKEN=${NETWORK_AUTH_TOKEN}" >> "$ENV_FILE"
            fi
            restrict_secret_file "$ENV_FILE"
            log_success "Set NODE_FLEET_TOKEN in ${ENV_FILE} (admission secret, decision D9)."
        fi
    fi

    log_info "Control API credential is in ${ENV_FILE} as NODE_NETWORK_AUTH_TOKEN."
    log_info "Send it as the 'X-Network-Auth-Token' header, or set NODE_AUTH_TOKEN for the dashboard."
    log_info "The operator's fleet token, if any, is NODE_FLEET_TOKEN -- a different secret (D9)."
}

# ------------------------------------------------------------------------------
# 4. Python Virtual Environment Setup & Dependencies Installation
# ------------------------------------------------------------------------------
# ROADMAP 3.5. The dashboard talks to the node's control API, which fails closed, so
# it needs the same credential the node was just given. Until now that meant reading
# packages/node/.env by hand and pasting the value into a second file -- "acceptable
# for you, not for a contributor", as the roadmap put it.
#
# Written only when the website is present and only when the file does not already
# exist, so this never clobbers a configured deployment. Under D6 both halves run on
# the same machine, which is what makes copying the value here correct rather than a
# secret-distribution problem.
configure_website_environment() {
    local WEB_DIR="${PROJECT_ROOT}/packages/website"
    local WEB_ENV="${WEB_DIR}/.env.local"

    [[ -d "$WEB_DIR" ]] || return 0

    if [[ "$DRY_RUN" == "true" ]]; then
        if [[ -f "$WEB_ENV" ]] && [[ "$FORCE" != "true" ]]; then
            log_dry_run "Would leave ${WEB_ENV} alone (exists; --force rewrites it),"
            log_dry_run "  setting its NODE_AUTH_TOKEN only if the node .env gains a new credential."
            return 0
        fi
        log_dry_run "Would configure ${WEB_ENV} with:"
        log_dry_run "  SCHEDULER_URL=${SCHEDULER_URL}"
        log_dry_run "  NODE_AUTH_TOKEN=<the same token written to packages/node/.env>"
        return 0
    fi

    if [[ -f "$WEB_ENV" ]] && [[ "$FORCE" != "true" ]]; then
        # The node .env just gained a credential, so the dashboard's copy is stale
        # and the two files disagree (M-c4c0520062). Update only that key.
        if [[ "$CREDENTIAL_ADDED" == "true" ]]; then
            if grep -q "^NODE_AUTH_TOKEN=" "$WEB_ENV"; then
                set_env_line NODE_AUTH_TOKEN "$AUTH_TOKEN_VAL" "$WEB_ENV"
            else
                echo "NODE_AUTH_TOKEN=${AUTH_TOKEN_VAL}" >> "$WEB_ENV"
            fi
            restrict_secret_file "$WEB_ENV"
            log_success "Set NODE_AUTH_TOKEN in ${WEB_ENV} to the node's new credential."
            return 0
        fi
        log_info "Left ${WEB_ENV} alone (already exists; --force overwrites)."
        return 0
    fi

    (
    umask 077
    rm -f "$WEB_ENV"
    cat <<EOF > "$WEB_ENV"
# Auto-generated by install.sh on $(date -u +"%Y-%m-%dT%H:%M:%SZ")
# NODE_AUTH_TOKEN must match NODE_NETWORK_AUTH_TOKEN in packages/node/.env or the
# dashboard gets 401 from the node's control API. The installer keeps them in step.
SCHEDULER_URL=${SCHEDULER_URL}
NODE_URL=http://localhost:8080
NODE_AUTH_TOKEN=${AUTH_TOKEN_VAL}
EOF
    )
    restrict_secret_file "$WEB_ENV"
    log_success "Created ${WEB_ENV} with the node credential already filled in."
}

setup_virtual_environment() {
    if [[ "$SKIP_VENV" == "true" ]]; then
        log_warn "Skipping Python virtual environment setup (--skip-venv specified)."
        return 0
    fi

    log_info "Setting up Python Virtual Environment in packages/node/.venv..."

    local VENV_DIR="${PROJECT_ROOT}/packages/node/.venv"

    if [[ "$DRY_RUN" == "true" ]]; then
        log_dry_run "Would create virtual environment at ${VENV_DIR} if missing."
        log_dry_run "Would run: ${VENV_DIR}/bin/pip install -e ${PROJECT_ROOT}/packages/shared"
        log_dry_run "Would run: ${VENV_DIR}/bin/pip install -e ${PROJECT_ROOT}/packages/node"
        return 0
    fi

    if [[ ! -d "$VENV_DIR" ]] || [[ "$FORCE" == "true" ]]; then
        python3 -m venv "$VENV_DIR"
        log_success "Created virtual environment at ${VENV_DIR}."
    else
        log_info "Virtual environment at ${VENV_DIR} already exists."
    fi

    log_info "Installing public-intelligence-node package and dependencies..."
    "${VENV_DIR}/bin/pip" install --upgrade pip setuptools wheel >/dev/null 2>&1 || true
    # shared FIRST. packages/node declares `public-intelligence-shared` as a
    # dependency, and that name is not on PyPI -- installing it from the local path
    # is what makes the node's own install resolve rather than failing on a lookup
    # for a package that does not exist anywhere. ROADMAP C8.
    "${VENV_DIR}/bin/pip" install -e "${PROJECT_ROOT}/packages/shared"
    "${VENV_DIR}/bin/pip" install -e "${PROJECT_ROOT}/packages/node"
    log_success "Successfully installed public-intelligence-node executable in virtual environment."
}

# ------------------------------------------------------------------------------
# 5. Executable Permissions & Symlinks
# ------------------------------------------------------------------------------
setup_executables() {
    log_info "Configuring runner executable permissions and links..."

    local LAUNCH_SCRIPT="${PROJECT_ROOT}/scripts/launch_host_node.sh"
    local NODE_RUNNER_LINK="${PROJECT_ROOT}/public-intelligence-node"
    local VENV_CLI="${PROJECT_ROOT}/packages/node/.venv/bin/public-intelligence-node"

    if [[ "$DRY_RUN" == "true" ]]; then
        log_dry_run "Would grant executable permissions (chmod +x) on install.sh and scripts/launch_host_node.sh."
        log_dry_run "Would link ${NODE_RUNNER_LINK} -> ${VENV_CLI} (or launch script)."
        return 0
    fi

    chmod +x "${PROJECT_ROOT}/install.sh" 2>/dev/null || true
    chmod +x "${LAUNCH_SCRIPT}" 2>/dev/null || true

    if [[ -x "$VENV_CLI" ]]; then
        ln -sf "$VENV_CLI" "$NODE_RUNNER_LINK"
    else
        ln -sf "$LAUNCH_SCRIPT" "$NODE_RUNNER_LINK"
    fi

    log_success "Host runner executable linked at ${NODE_RUNNER_LINK}."
}

# ------------------------------------------------------------------------------
# Main Execution Sequence
# ------------------------------------------------------------------------------
detect_hardware
check_prerequisites
configure_environment
configure_website_environment
setup_virtual_environment
setup_executables

echo ""
echo -e "${GREEN}=============================================================================="
if [[ "$DRY_RUN" == "true" ]]; then
    echo -e "       [DRY-RUN] Installation Simulation Complete (No changes written)      "
else
    echo -e "         Public Intelligence Host Node Installation Completed Successfully!   "
fi
echo -e "==============================================================================${NC}"

# --start turns install into install-and-run, and it launches ONLY here -- after every
# step above has succeeded. `set -e` means a failed install never reaches this line, so
# the one-command path (bootstrap.sh) cannot end in "installed nothing, started a daemon,
# and reported success" -- which is ROADMAP D-3, a defect this repo has already shipped.
LAUNCHER="${PROJECT_ROOT}/scripts/launch_host_node.sh"
if [[ "$DRY_RUN" == "true" ]]; then
    if [[ "$START_NODE" == "true" ]]; then
        log_dry_run "Would start the host node daemon: ${LAUNCHER} start"
    fi
elif [[ "$START_NODE" == "true" ]]; then
    log_info "Starting the host node daemon (--start)..."
    # The launcher returns success only once the node answers /health, and exits
    # non-zero otherwise (1: it died; 3: alive but never answered), so a node that
    # does not come up fails loudly here rather than being reported as running.
    "$LAUNCHER" start
    echo ""
    echo "Your node is running. Manage it with:"
    echo "  ${LAUNCHER} status"
    echo "  ${LAUNCHER} logs"
    echo "  ${LAUNCHER} stop"
else
    echo "To start the host node daemon:"
    echo "  ./scripts/launch_host_node.sh start"
    echo ""
    echo "To check daemon status:"
    echo "  ./scripts/launch_host_node.sh status"
    echo ""
    echo "To run CLI directly:"
    echo "  ./public-intelligence-node --host 0.0.0.0 --port 8080"
fi
echo ""
