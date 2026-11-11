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
is_running() {
    local pid recorded
    pid=$(get_pid)
    [[ "$pid" =~ ^[0-9]+$ ]] || return 1
    kill -0 "$pid" 2>/dev/null || return 1
    [[ -f "$ID_FILE" ]] || return 1
    recorded=$(cat "$ID_FILE")
    [[ -n "$recorded" && "$(identity_of "$pid")" == "$recorded" ]]
}

start_node() {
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

    (
        cd "$NODE_DIR" || exit 1
        export PYTHONPATH="${NODE_DIR}/src:${PYTHONPATH:-}"
        nohup "${EXEC_CMD[@]}" >> "$LOG_FILE" 2>&1 &
        echo $! > "$PID_FILE"
        disown $! 2>/dev/null || true
    )

    sleep 1

    # Recorded once the interpreter has settled (a framework Python re-execs at
    # startup); the PID is the child this launcher spawned a second ago.
    local launched
    launched=$(get_pid)
    if [[ "$launched" =~ ^[0-9]+$ ]] && kill -0 "$launched" 2>/dev/null; then
        identity_of "$launched" > "$ID_FILE"
    fi

    if is_running; then
        local pid
        pid=$(get_pid)
        echo "Host node daemon started successfully (PID: ${pid})."
    else
        echo "Failed to start host node daemon. Check ${LOG_FILE} for error logs."
        rm -f "$PID_FILE" "$ID_FILE"
        exit 1
    fi
}

stop_node() {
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
    if is_running; then
        local pid
        pid=$(get_pid)
        echo "Host node daemon is RUNNING (PID: ${pid})."
        echo "Log file: ${LOG_FILE}"
        echo "Endpoint: http://${HOST}:${PORT}"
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
