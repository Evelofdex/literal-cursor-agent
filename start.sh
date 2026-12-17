#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ ! -x .venv/bin/python ]]; then
  echo "Virtual environment not found. Run ./install.sh first."
  exit 1
fi

DETACH=0
PASS_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --detach|-d)
      DETACH=1
      ;;
    --_detached)
      DETACH=0
      ;;
    *)
      PASS_ARGS+=("$arg")
      ;;
  esac
done

if (( DETACH == 1 )); then
  LOG_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/cursor-ai-agent"
  mkdir -p "$LOG_DIR"
  LOG_FILE="$LOG_DIR/app.log"
  setsid "$ROOT_DIR/start.sh" --_detached "${PASS_ARGS[@]}" >"$LOG_FILE" 2>&1 < /dev/null &
  BG_PID=$!
  echo "Kursor AI Agent started in background (PID $BG_PID). Log: $LOG_FILE"
  exit 0
fi

YDOTOOLD_PID=""
cleanup() {
  if [[ -n "${YDOTOOLD_PID}" ]] && kill -0 "${YDOTOOLD_PID}" 2>/dev/null; then
    kill "${YDOTOOLD_PID}" 2>/dev/null || true
    wait "${YDOTOOLD_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

if ! pgrep -x ydotoold >/dev/null 2>&1; then
  if command -v ydotoold >/dev/null 2>&1; then
    ydotoold >/dev/null 2>&1 &
    YDOTOOLD_PID=$!
    # Wait briefly for /tmp/.ydotool_socket to appear
    for _ in {1..20}; do
      if [[ -S /tmp/.ydotool_socket ]] || [[ -S "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/.ydotool_socket" ]]; then
        break
      fi
      sleep 0.05
    done
  else
    echo "Warning: ydotoold not found. Mouse/keyboard simulation will not work." >&2
  fi
fi

.venv/bin/python run.py "${PASS_ARGS[@]}"
