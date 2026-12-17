#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ ! -x .venv/bin/python ]]; then
  echo "Virtual environment not found. Run ./install.sh first."
  exit 1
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

.venv/bin/python run.py "$@"
