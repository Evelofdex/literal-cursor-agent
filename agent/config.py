from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def get_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "cursor-ai-agent"


CONFIG_DIR = get_config_dir()
CONFIG_PATH = CONFIG_DIR / "config.json"
PREFERENCE_PATH = CONFIG_DIR / "preference-settings.json"

PREFERENCE_KEYS = (
    "control_mode",
    "ui_theme",
    "ui_font_scale",
    "ui_scale",
    "cursor_accent",
    "restore_cursor",
    "batch_delay_ms",
    "glide_ms",
)

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "9router": {
        "label": "9router (Local AI Router)",
        "base_url": "http://localhost:20128/v1",
        "default_key": "9router",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_key": "",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_key": "",
    },
    "ollama": {
        "label": "Ollama (Local)",
        "base_url": "http://localhost:11434/v1",
        "default_key": "ollama",
    },
    "gemini": {
        "label": "Gemini (OpenAI-Compat)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_key": "",
    },
}

DEFAULT_CONFIG: dict[str, Any] = {
    "provider": "9router",
    "control_mode": "api",
    "base_url": "http://localhost:20128/v1",
    "api_key": "9router",
    "model": "",
    "vision_enabled": True,
    "som_enabled": True,
    "max_steps": 45,
    "restore_cursor": True,
    "glide_ms": 110,
    "batch_delay_ms": 40,
    "always_show_cursor": True,
    "cursor_name": "Type here...",
    "cursor_accent": "#38bdf8",
    "screenshot_width": 1440,
    "ui_theme": "blue",
    "ui_font_scale": 1.0,
    "ui_scale": 1.0,
}


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    for path in (CONFIG_PATH, PREFERENCE_PATH):
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if k in DEFAULT_CONFIG or k == "system_prompt_extra":
                            cfg[k] = v
            except Exception:
                pass
    return cfg


def save_preferences(updates: dict[str, Any]) -> dict[str, Any]:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    prefs: dict[str, Any] = {}
    if PREFERENCE_PATH.exists():
        try:
            raw = json.loads(PREFERENCE_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                prefs.update(raw)
        except Exception:
            pass
    for k in PREFERENCE_KEYS:
        if k in updates and updates[k] is not None:
            prefs[k] = updates[k]
    tmp = PREFERENCE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(prefs, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(PREFERENCE_PATH)
    return prefs


def save_config(updates: dict[str, Any]) -> dict[str, Any]:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    pref_updates: dict[str, Any] = {}
    for k, v in updates.items():
        if v is not None:
            cfg[k] = v
            if k in PREFERENCE_KEYS:
                pref_updates[k] = v
    if pref_updates:
        save_preferences(pref_updates)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(CONFIG_PATH)
    return cfg


def get_mcp_clients_dir() -> Path:
    return CONFIG_DIR / "mcp_clients"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def read_mcp_status() -> dict[str, Any]:
    clients: list[dict[str, Any]] = []
    cdir = get_mcp_clients_dir()
    if cdir.is_dir():
        for p in sorted(cdir.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                pid = int(data.get("pid") or 0)
                if not _pid_alive(pid):
                    try:
                        p.unlink()
                    except OSError:
                        pass
                    continue
                clients.append(
                    {
                        "pid": pid,
                        "client": str(data.get("client") or "MCP Client"),
                        "last_tool": str(data.get("last_tool") or ""),
                        "connected_at": float(data.get("connected_at") or 0.0),
                        "last_seen": float(data.get("last_seen") or 0.0),
                    }
                )
            except Exception:
                continue

    clients.sort(key=lambda c: c["last_seen"], reverse=True)
    if clients:
        return {
            "connected": True,
            "count": len(clients),
            "clients": clients,
            "client": clients[0]["client"],
            "pid": clients[0]["pid"],
            "last_tool": clients[0]["last_tool"],
            "last_seen": clients[0]["last_seen"],
        }
    return {"connected": False, "count": 0, "clients": [], "client": "", "pid": 0, "last_tool": "", "last_seen": 0.0}
