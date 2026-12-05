#!/usr/bin/env bash
# ==============================================================================
# Public Intelligence - Host Node Daemon Launcher Harness
# ==============================================================================
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
NODE_DIR="${PROJECT_ROOT}/packages/node"
PID_FILE="${NODE_DIR}/node.pid"
ID_FILE="${NODE_DIR}/node.identity"
LOG_FILE="${NODE_DIR}/node.log"
VENV_PYTHON="${NODE_DIR}/.venv/bin/python3"
VENV_NODE_CLI="${NODE_DIR}/.venv/bin/public-intelligence-node"

# Default host/port if not specified
HOST="${NODE_HOST:-0.0.0.0}"
PORT="${NODE_PORT:-8080}"

usage() {
    echo "Usage: $0 {start|stop|restart|status|logs} [options]"
    echo ""
    echo "Commands:"
    echo "  start     Launch host node in background daemon mode"
    echo "  stop      Gracefully stop host node daemon"
    echo "  restart   Restart host node daemon"
    echo "  status    Check host node daemon status"
    echo "  logs      Follow host node log output"
    echo ""
    echo "Options:"
    echo "  --host IP    Host interface to bind (default: 0.0.0.0)"
    echo "  --port PORT  Port to listen on (default: 8080)"
    echo "  -h, --help   Show this help message"
    exit 1
}

ACTION="${1:-}"
if [[ -z "$ACTION" ]]; then
    usage
fi
shift || true

while [[ $# -gt 0 ]]; do
    case "$1" in
        --host)
            HOST="$2"
            shift 2
            ;;
        --port)
            PORT="$2"
            shift 2
            ;;
        -h|--help)
            usage
            ;;
        *)
            echo "Unknown option: $1"
            usage
            ;;
    esac
done

get_pid() {
    if [[ -f "$PID_FILE" ]]; then
        cat "$PID_FILE"
    fi
}

# A process's identity: its start time and full command line, exactly as ps prints
# them. PID reuse cannot reproduce both, and an exec into something else changes the
# command line.
identity_of() {
    ps -ww -p "$1" -o lstart=,command= 2>/dev/null
}

# A live PID is not enough: node.pid outlives its process, and once the OS reuses
# the number this called a stranger the node -- and `stop` sent it SIGTERM, then
# SIGKILL (M-2588cde215, M-cfded2f215). Nor is a command line that merely CONTAINS
# `node.main`: any `grep node.main` passed. The PID counts only while its identity is
# exactly the one `start` recorded for the process it launched. (argv[0] cannot be
# matched instead: a macOS framework Python re-execs, so ps shows Python.app, not the
# venv interpreter the launcher ran.)
#
# A pid file with NO identity file is what the previous launcher left behind. Reading
# that as "stopped" let `stop` delete node.pid and orphan a running daemon, so such a
# PID counts as the node only if its whole command line is one the launcher uses, and
# a live PID that fails that check is left alone -- process and pid file both.
#
# Returns 0: the node. 1: not running (no PID, dead, or the PID changed hands since
# `start` recorded it). 2: alive but unverifiable; do not signal it, do not forget it.
node_state() {
    local pid recorded
    pid=$(get_pid)
    [[ "$pid" =~ ^[0-9]+$ ]] || return 1
    kill -0 "$pid" 2>/dev/null || return 1
    if [[ -f "$ID_FILE" ]]; then
        recorded=$(cat "$ID_FILE")
        [[ -n "$recorded" && "$(identity_of "$pid")" == "$recorded" ]] && return 0
        return 1
    fi
    if started_by_older_launcher "$pid"; then
        echo "Warning: PID ${pid} was started by an older launcher (no ${ID_FILE##*/});" \
            "recognised by its command line. Restart it to record an identity."
        return 0
    fi
    return 2
}

is_running() {
    node_state
}

ere_quote() {
    printf '%s' "$1" | sed 's/[][\.*^$+?(){}|]/\\&/g'
}

# A process's working directory, physical, or nothing if it cannot be read.
cwd_of() {
    if [[ -e "/proc/$1/cwd" ]]; then
        readlink "/proc/$1/cwd" 2>/dev/null
    elif command -v lsof >/dev/null 2>&1; then
        lsof -a -p "$1" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -n 1
    fi
}

# Whether the process runs inside this checkout. `start` always launches from
# NODE_DIR; a node.main from another checkout has the same command line, and `stop`
# killed it (the `-m node.main` form names no path at all). An unreadable cwd is not
# inside: the caller then refuses rather than signals.
runs_in_this_checkout() {
    local cwd root
    cwd=$(cwd_of "$1")
    root=$(cd "$PROJECT_ROOT" && pwd -P)
    [[ -n "$cwd" ]] && [[ "$cwd" == "$root" || "$cwd" == "$root"/* ]]
}

# The command lines `start` launches, matched whole -- never as a substring, so
# `grep node.main` or an editor on node/main.py is not the node. The interpreter is
# the venv's own, a space-free path ending in python/Python (a macOS framework Python
# re-execs as .../Python.app/Contents/MacOS/Python), or a bare `python3`. And the
# process must be running inside this checkout.
started_by_older_launcher() {
    local cmd venv interp args re
    runs_in_this_checkout "$1" || return 1
    cmd=$(ps -ww -p "$1" -o command= 2>/dev/null) || return 1
    cmd="${cmd#"${cmd%%[![:space:]]*}"}"
    venv=$(ere_quote "${NODE_DIR}/.venv/bin")
    interp="(${venv}/python[0-9.]*|[^ ]*/[Pp]ython[0-9.]*|python3)"
    args=" --host [^ ]+ --port [^ ]+$"
    re="^(${interp} )?${venv}/public-intelligence-node${args}"
    [[ "$cmd" =~ $re ]] && return 0
    re="^${interp} -m node[.]main${args}"
    [[ "$cmd" =~ $re ]]
}

refuse_unverified() {
    local pid
    pid=$(get_pid)
    echo "PID ${pid} in ${PID_FILE} is alive, but nothing confirms it is the node:"
    echo "there is no ${ID_FILE##*/}, and its command line is not one this launcher uses:"
    echo "  $(ps -ww -p "$pid" -o command= 2>/dev/null)"
    echo "Not signalling it, and leaving ${PID_FILE} in place."
    echo "If it is your node, stop it yourself (kill ${pid}) and delete ${PID_FILE}."
    echo "If it is not, delete ${PID_FILE}. Then run: $0 start"
}

start_node() {
    local state=0
    node_state >/dev/null || state=$?
    if [[ $state -eq 2 ]]; then
        refuse_unverified
        exit 1
    fi
    if is_running; then
        local pid
        pid=$(get_pid)
        echo "Host node daemon is already running (PID: ${pid})."
        return 0
    fi

    echo "Starting Public Intelligence Host Node daemon..."
    rm -f "$ID_FILE"

    # An array, not a string. `nohup $EXEC_CMD` relied on word splitting to turn one
    # string back into a command and its arguments, which meant any path containing a
    # space -- `/Users/Jane Smith/...`, an entirely ordinary home directory -- split in
    # the wrong places and the daemon never started. Shellcheck flags the string form
    # (SC2086) and quoting it would have been worse: it would exec a single binary
    # whose name contains spaces. See specs/installer-actually-installs.md.
    local -a EXEC_CMD
    if [[ -x "$VENV_NODE_CLI" ]]; then
        EXEC_CMD=("$VENV_NODE_CLI" --host "$HOST" --port "$PORT")
    elif [[ -x "$VENV_PYTHON" ]]; then
        EXEC_CMD=("$VENV_PYTHON" -m node.main --host "$HOST" --port "$PORT")
    else
        EXEC_CMD=(python3 -m node.main --host "$HOST" --port "$PORT")
    fi

    echo "Executable command: ${EXEC_CMD[*]}"
    echo "Output log: ${LOG_FILE}"

    # node.log is appended to on every start and nothing else bounds it (M-2d6efcab49).
    # Past NODE_LOG_MAX_BYTES (default 10 MiB) the previous log becomes node.log.1,
    # replacing the one before. This bounds growth across starts. A single run's own
    # output is not capped.
    local max_bytes="${NODE_LOG_MAX_BYTES:-10485760}"
    if [[ -f "$LOG_FILE" ]] && (( $(wc -c < "$LOG_FILE") > max_bytes )); then
        mv -f "$LOG_FILE" "${LOG_FILE}.1"
    fi

    (
        cd "$NODE_DIR" || exit 1
        export PYTHONPATH="${NODE_DIR}/src:${PYTHONPATH:-}"
        nohup "${EXEC_CMD[@]}" >> "$LOG_FILE" 2>&1 &
        echo $! > "$PID_FILE"
        disown $! 2>/dev/null || true
    )

    sleep 1

    # One kill -0 a second after launch passed a daemon that died a moment later, e.g.
    # on a port already in use (M-0ac87f9c1c). And a live process is not a ready node:
    # success used to be claimed for any process still alive, whether or not its HTTP
    # server ever came up (M-955ef6a121). Wait up to NODE_START_WAIT_SECONDS (default
    # 30) for /health to answer; the process exiting fails the start below, and a
    # process that never answers is reported as not ready.
    local wait_max="${NODE_START_WAIT_SECONDS:-30}" waited=1 probe_host="$HOST" watched
    local answered=false have_curl=false
    command -v curl >/dev/null 2>&1 && have_curl=true
    [[ "$probe_host" == "0.0.0.0" ]] && probe_host="127.0.0.1"
    while (( waited <= wait_max )); do
        watched=$(get_pid)
        if ! [[ "$watched" =~ ^[0-9]+$ ]] || ! kill -0 "$watched" 2>/dev/null; then
            break
        fi
        if [[ "$have_curl" == "true" ]] \
            && curl --noproxy "*" -fsS -m 2 "http://${probe_host}:${PORT}/health" >/dev/null 2>&1; then
            answered=true
            break
        fi
        (( waited == wait_max )) && break
        sleep 1
        waited=$((waited + 1))
    done

    # Recorded once the interpreter has settled (a framework Python re-execs at
    # startup); the PID is the child this launcher spawned a second ago.
    local launched
    launched=$(get_pid)
    if [[ "$launched" =~ ^[0-9]+$ ]] && kill -0 "$launched" 2>/dev/null; then
        identity_of "$launched" > "$ID_FILE"
    fi

    if is_running && [[ "$answered" == "true" ]]; then
        local pid
        pid=$(get_pid)
        echo "Host node daemon started successfully (PID: ${pid}); /health answered."
        report_registration
    elif is_running; then
        # Alive but not shown to serve. Left running, pid and identity kept, so it can
        # still come up and `stop` can still end it -- but not called a success.
        local pid reason
        pid=$(get_pid)
        reason="http://${probe_host}:${PORT}/health did not answer within ${wait_max}s"
        [[ "$have_curl" == "true" ]] || reason="/health could not be checked (curl is not installed)"
        echo "Host node daemon is running (PID: ${pid}) but NOT confirmed ready: ${reason}."
        echo "It was left running. Check ${LOG_FILE}, then: $0 status, or $0 stop."
        exit 3
    else
        echo "Failed to start host node daemon. Check ${LOG_FILE} for error logs."
        rm -f "$PID_FILE" "$ID_FILE"
        exit 1
    fi
}

# Whether the node registered with the Scheduler, and if it was refused, why.
# The daemon running says nothing about that: a wrong fleet token is a 401 loop
# that only the log showed. The node reports the reason on /health/ready; this
# prints it. It reports and never changes an exit status.
# See specs/launcher-says-whether-the-node-registered.md.
report_registration() {
    local probe_host="$HOST" ready="" kind hint
    [[ "$probe_host" == "0.0.0.0" ]] && probe_host="127.0.0.1"
    if command -v curl >/dev/null 2>&1; then
        # No -f: a node that has not registered answers 503, and that body is the
        # one that says why. With -f curl discarded it and this printed "unknown".
        ready=$(curl --noproxy "*" -sS -m 3 "http://${probe_host}:${PORT}/health/ready" 2>/dev/null || true)
    fi
    if [[ "$ready" != *'"scheduler_registered"'* ]]; then
        echo "Registration: unknown (could not read http://${probe_host}:${PORT}/health/ready)."
        return 0
    fi
    if [[ "$ready" =~ \"scheduler_registered\":[[:space:]]*true ]]; then
        echo "Registration: registered with the Scheduler."
        return 0
    fi
    kind=$(printf '%s' "$ready" | sed -n 's/.*"registration_error":[[:space:]]*"\([^"]*\)".*/\1/p')
    hint=$(printf '%s' "$ready" | sed -n 's/.*"registration_hint":[[:space:]]*"\([^"]*\)".*/\1/p')
    if [[ -n "$kind" ]]; then
        echo "Registration: NOT registered with the Scheduler (${kind})."
        [[ -n "$hint" ]] && echo "  ${hint}"
    else
        echo "Registration: not registered yet. The node registers in the background;"
        echo "  check again with: $0 status"
    fi
    return 0
}

stop_node() {
    local state=0
    node_state >/dev/null || state=$?
    if [[ $state -eq 2 ]]; then
        refuse_unverified
        return 1
    fi
    if ! is_running; then
        echo "Host node daemon is not running."
        rm -f "$PID_FILE" "$ID_FILE"
        return 0
    fi

    local pid
    pid=$(get_pid)
    echo "Stopping host node daemon (PID: ${pid})..."

    kill -15 "$pid" 2>/dev/null || true

    local count=0
    while kill -0 "$pid" 2>/dev/null; do
        sleep 1
        count=$((count + 1))
        if [[ $count -ge 10 ]]; then
            # Ask again: ten seconds is long enough for the PID to change hands.
            if is_running; then
                echo "Process ${pid} did not exit within 10 seconds. Sending SIGKILL..."
                kill -9 "$pid" 2>/dev/null || true
            else
                echo "Process ${pid} is no longer the node daemon. Not sending SIGKILL."
            fi
            break
        fi
    done

    rm -f "$PID_FILE" "$ID_FILE"
    echo "Host node daemon stopped."
}

status_node() {
    local state=0
    node_state >/dev/null || state=$?
    if [[ $state -eq 2 ]]; then
        echo "Host node daemon status is UNKNOWN."
        refuse_unverified
        return 1
    fi
    if is_running; then
        local pid
        pid=$(get_pid)
        echo "Host node daemon is RUNNING (PID: ${pid})."
        echo "Log file: ${LOG_FILE}"
        echo "Endpoint: http://${HOST}:${PORT}"
        report_registration
    else
        echo "Host node daemon is STOPPED."
        if [[ -f "$PID_FILE" ]]; then
            echo "Warning: Stale PID file found at ${PID_FILE}."
        fi
        return 1
    fi
}

logs_node() {
    if [[ ! -f "$LOG_FILE" ]]; then
        echo "Log file ${LOG_FILE} does not exist yet."
        exit 1
    fi
    echo "Tailing ${LOG_FILE} (Ctrl+C to exit)..."
    tail -n 50 -f "$LOG_FILE"
}

case "$ACTION" in
    start)
        start_node
        ;;
    stop)
        stop_node
        ;;
    restart)
        stop_node
        sleep 1
        start_node
        ;;
    status)
        status_node
        ;;
    logs)
        logs_node
        ;;
    *)
        usage
        ;;
esac
