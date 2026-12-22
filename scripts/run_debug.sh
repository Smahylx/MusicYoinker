#!/usr/bin/env bash
set -euo pipefail

# Launch MusicYoinker with verbose debug logging, Python faulthandler, and Qt warnings.
# Usage:
#   ./scripts/run_debug.sh
#   ./scripts/run_debug.sh --log-file /tmp/musicyoinker-debug.log

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_FILE=""
APP_ARGS=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        --log-file)
            if [[ $# -lt 2 ]]; then
                echo "Error: --log-file requires a path argument" >&2
                exit 1
            fi
            LOG_FILE="$2"
            shift 2
            ;;
        *)
            APP_ARGS+=("$1")
            shift
            ;;
    esac
done

export PYTHONPATH="${ROOT_DIR}/src${PYTHONPATH:+:${PYTHONPATH}}"
export PYTHONUNBUFFERED=1
export PYTHONFAULTHANDLER=1
export MUSICYOINKER_DEBUG=1
export QT_LOGGING_RULES="${QT_LOGGING_RULES:-*.warning=true;qt.qpa.input.*=false;qt.pyside.*=false}"

BIN_DIR="${XDG_DATA_HOME:-${HOME}/.local/share}/musicyoinker/bin"
echo "=== MusicYoinker Debug Launch ==="
echo "Repo:      ${ROOT_DIR}"
echo "Python:    $(python3 --version)"
echo "Managed:   ${BIN_DIR}"
echo "================================="

if [[ -n "${LOG_FILE}" ]]; then
    echo "Writing debug output to: ${LOG_FILE}"
    exec python3 -X faulthandler -m musicyoinker --debug "${APP_ARGS[@]}" 2>&1 | tee "${LOG_FILE}"
else
    exec python3 -X faulthandler -m musicyoinker --debug "${APP_ARGS[@]}"
fi
