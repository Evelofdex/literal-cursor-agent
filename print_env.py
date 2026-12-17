#!/usr/bin/env python3
"""Print live Wayland/Hyprland/X11/DBus/ydotool env vars for MCP client configs."""
from __future__ import annotations

import argparse
import json
import os

from agent.linux_backend import _ensure_wayland_env

ENV_KEYS = (
    "XDG_RUNTIME_DIR",
    "WAYLAND_DISPLAY",
    "HYPRLAND_INSTANCE_SIGNATURE",
    "DISPLAY",
    "DBUS_SESSION_BUS_ADDRESS",
    "YDOTOOL_SOCKET",
)


def collect_env() -> dict[str, str]:
    _ensure_wayland_env()
    return {k: os.environ[k] for k in ENV_KEYS if os.environ.get(k)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Print live desktop env vars for MCP configs.")
    parser.add_argument("--format", choices=("json", "yaml", "shell"), default="json")
    args = parser.parse_args()

    env = collect_env()
    if args.format == "yaml":
        print("env:")
        for k, v in env.items():
            print(f'  {k}: "{v}"')
    elif args.format == "shell":
        for k, v in env.items():
            print(f'export {k}="{v}"')
    else:
        print(json.dumps(env, indent=2))


if __name__ == "__main__":
    main()
