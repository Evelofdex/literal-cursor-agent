#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "==> Checking system tools (Arch/Hyprland/Wayland)..."
missing=()
for bin in python3 grim hyprctl ydotool ydotoold wl-copy wl-paste tesseract; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    missing+=("$bin")
  fi
done

if (( ${#missing[@]} > 0 )); then
  echo "Warning: Missing system binaries: ${missing[*]}"
  echo "On Arch Linux, install with:"
  echo "  sudo pacman -S python grim hyprland ydotool wl-clipboard tesseract tesseract-data-eng"
fi

echo "==> Creating .venv..."
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo "==> Building start.bin launcher..."
if command -v gcc >/dev/null 2>&1; then
  gcc -O2 -Wall -Wextra -o start.bin launcher.c
else
  echo "Warning: gcc not found; skipping start.bin build." >&2
fi

echo ""
echo "Done! Start the agent (detached) with:"
echo "  ./start.bin"
echo "  ./start.bin --headless"
