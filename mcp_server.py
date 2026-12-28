#!/usr/bin/env python3
"""Zero-dependency stdio MCP server exposing cursor-ai-agent desktop control tools.

Allows an external AI agent (Antigravity, Claude, Cursor, etc.) to inspect and
control the desktop directly without needing an extra LLM API key or 9Router.
"""
from __future__ import annotations

import base64
import io
import json
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any

from PIL import Image

from agent import config as agent_config
from agent import linux_backend as wb
from agent.bridge import PORT_FILE

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "cursor-ai-desktop", "version": "1.0.0"}
DEFAULT_SHOT_PATH = "/tmp/cursor-ai-mcp-shot.png"

PROMPTS: list[dict[str, Any]] = [
    {
        "name": "desktop-control-guide",
        "description": "Best practices for using cursor-ai-desktop MCP tools (coordinate scaling, batch_actions, find_text, focus, scrolling).",
        "arguments": [],
    }
]

_DESKTOP_GUIDE_TEXT = (
    "Use cursor-ai-desktop MCP tools efficiently:\n"
    "1. Call screen_info + screenshot (max_width=2160 for 1:1, or region={x,y,w,h} for fast crops).\n"
    "2. Map screenshot coordinates (ix, iy) to screen coords: "
    "sx = region.x + round(ix * region.w / image_size.w), sy = region.y + round(iy * region.h / image_size.h).\n"
    "3. Use find_text(query=...) to locate exact text/button centers via OCR.\n"
    "4. Use batch_actions to run static click/focus/type/hotkey sequences in one call.\n"
    "5. Call window_action(action='focus', target=...) before type_text or press_hotkey (follow_mouse may shift focus).\n"
    "6. For long lists, click inside and use press_hotkey('pagedown') or 'end'.\n"
    "7. The blue AI cursor (kursor-ai-cursor) marks the latest MCP action coordinate, separate from the user's real cursor."
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "screen_info",
        "description": "Get monitors, cursor position, active window, and open windows.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "screenshot",
        "description": "Capture a monitor or screen region as PNG (returns MCP image + saved path).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "monitor": {"type": "integer", "description": "Monitor index (default: focused monitor)."},
                "region": {
                    "type": "object",
                    "description": "Optional {x, y, w, h} in logical screen coordinates.",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "w": {"type": "integer"},
                        "h": {"type": "integer"},
                    },
                    "required": ["x", "y", "w", "h"],
                },
                "max_width": {"type": "integer", "default": 1440, "description": "Downscale width if larger."},
                "save_path": {"type": "string", "default": DEFAULT_SHOT_PATH},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mouse_move",
        "description": "Move the pointer to global coordinates (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mouse_click",
        "description": "Move to (x, y) and click a mouse button.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "clicks": {"type": "integer", "default": 1, "minimum": 1, "maximum": 3},
            },
            "required": ["x", "y"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mouse_drag",
        "description": "Drag from (x1, y1) to (x2, y2).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x1": {"type": "integer"},
                "y1": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
            },
            "required": ["x1", "y1", "x2", "y2"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mouse_scroll",
        "description": "Scroll at (x, y). Positive dy scrolls up, negative scrolls down.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "dy": {"type": "integer", "default": 0},
                "dx": {"type": "integer", "default": 0},
            },
            "required": ["x", "y"],
            "additionalProperties": False,
        },
    },
    {
        "name": "type_text",
        "description": "Type text at the current focus.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "delay_ms": {"type": "integer", "default": 4},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "press_hotkey",
        "description": "Press a key or hotkey combo, e.g. 'ctrl+c', 'alt+tab', 'enter'.",
        "inputSchema": {
            "type": "object",
            "properties": {"keys": {"type": "string"}},
            "required": ["keys"],
            "additionalProperties": False,
        },
    },
    {
        "name": "window_action",
        "description": "Focus, close, minimize, maximize, or restore a window by title/class/address.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["focus", "close", "minimize", "maximize", "restore"]},
                "target": {"type": "string"},
            },
            "required": ["action", "target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "clipboard",
        "description": "Get or set clipboard text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "set"]},
                "text": {"type": "string", "default": ""},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "find_text",
        "description": "Run OCR on a monitor or region and return matching text elements with global (x, y) centers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": "", "description": "Optional text to search for (empty = list all detected text)."},
                "monitor": {"type": "integer", "description": "Optional monitor index."},
                "region": {
                    "type": "object",
                    "description": "Optional {x, y, w, h} in logical screen coordinates.",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "w": {"type": "integer"},
                        "h": {"type": "integer"},
                    },
                    "required": ["x", "y", "w", "h"],
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "batch_actions",
        "description": "Execute multiple desktop actions sequentially in a single MCP call (supports mouse_move, mouse_click, mouse_drag, mouse_scroll, type_text, press_hotkey, window_action, clipboard, or sleep).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "actions": {
                    "type": "array",
                    "description": "Ordered list of {tool, args} steps (max 30).",
                    "items": {
                        "type": "object",
                        "properties": {
                            "tool": {"type": "string"},
                            "args": {"type": "object", "default": {}},
                        },
                        "required": ["tool"],
                    },
                },
                "delay_ms": {"type": "integer", "description": "Pause in ms between steps (defaults to UI setting batch_delay_ms, 40 ms)."},
            },
            "required": ["actions"],
            "additionalProperties": False,
        },
    },
    {
        "name": "bridge_status",
        "description": "Check whether the AgentBridge UI/cursor overlay is connected and responsive.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


def _text_result(payload: Any) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}


_CACHED_PORT: int | None = None
_WARNED_FALLBACK = False


def _read_bridge_port() -> int | None:
    global _CACHED_PORT
    if _CACHED_PORT is not None:
        return _CACHED_PORT
    if not PORT_FILE.exists():
        return None
    try:
        port = int(PORT_FILE.read_text(encoding="utf-8").strip())
        if 0 < port <= 65535:
            _CACHED_PORT = port
            return port
    except (OSError, ValueError):
        pass
    return None


def _invalidate_bridge_port(failed_port: int | None, reason: str, *, remove_file: bool = False) -> None:
    global _CACHED_PORT, _WARNED_FALLBACK
    _CACHED_PORT = None
    if remove_file and failed_port is not None and PORT_FILE.exists():
        try:
            cur = int(PORT_FILE.read_text(encoding="utf-8").strip())
            if cur == failed_port:
                PORT_FILE.unlink()
        except Exception:
            pass
    if not _WARNED_FALLBACK:
        _WARNED_FALLBACK = True
        print(f"[cursor-ai-mcp] bridge unavailable ({reason}); falling back to direct backend", file=sys.stderr)


def _bridge_call(payload: dict[str, Any], timeout: float = 5.0) -> dict[str, Any] | None:
    """Forward an action to the running AgentBridge TCP server so the AI cursor & restore_cursor apply."""
    global _WARNED_FALLBACK
    port = _read_bridge_port()
    if port is None:
        return None
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            chunks: list[bytes] = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
                if b"\n" in data:
                    break
            raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
            if not raw:
                _invalidate_bridge_port(port, "empty response", remove_file=False)
                return None
            _WARNED_FALLBACK = False
            return json.loads(raw.splitlines()[0])
    except ConnectionRefusedError as exc:
        _invalidate_bridge_port(port, str(exc), remove_file=True)
        return None
    except Exception as exc:
        # Do NOT unlink PORT_FILE on timeouts or transient socket errors —
        # the AgentBridge daemon may still be alive and just busy.
        _invalidate_bridge_port(port, str(exc), remove_file=False)
        return None


def _capture_screenshot(args: dict[str, Any]) -> dict[str, Any]:
    save_path = str(args.get("save_path") or DEFAULT_SHOT_PATH)
    res = _bridge_call(
        {
            "cmd": "screenshot",
            "monitor": args.get("monitor"),
            "region": args.get("region"),
            "max_width": args.get("max_width", 1440),
            "save_path": save_path,
        },
        timeout=10.0,
    )
    if res is not None and res.get("ok"):
        png_bytes = Path(res["saved_path"]).read_bytes()
        meta = {
            "region": res["region"],
            "image_size": res["image_size"],
            "saved_path": res["saved_path"],
            "bridge": True,
        }
        return {
            "content": [
                {"type": "image", "data": base64.b64encode(png_bytes).decode("ascii"), "mimeType": "image/png"},
                {"type": "text", "text": json.dumps(meta, ensure_ascii=False)},
            ]
        }

    mons = wb.get_monitors()
    reg = args.get("region")
    if isinstance(reg, dict):
        rx, ry, rw, rh = int(reg["x"]), int(reg["y"]), max(1, int(reg["w"])), max(1, int(reg["h"]))
    else:
        mon_idx = args.get("monitor")
        if mon_idx is not None and 0 <= int(mon_idx) < len(mons):
            m = mons[int(mon_idx)]
        else:
            m = next((x for x in mons if x.get("focused")), mons[0])
        rx, ry, rw, rh = int(m["x"]), int(m["y"]), int(m["logical_w"]), int(m["logical_h"])

    img = wb.capture_region_mss(rx, ry, rw, rh)
    max_w = int(args.get("max_width") or 1440)
    if max_w > 0 and img.width > max_w:
        nh = max(1, round(img.height * (max_w / img.width)))
        img = img.resize((max_w, nh), Image.Resampling.BILINEAR)

    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=1)
    png_bytes = buf.getvalue()

    Path(save_path).parent.mkdir(parents=True, exist_ok=True)
    Path(save_path).write_bytes(png_bytes)

    meta = {
        "region": {"x": rx, "y": ry, "w": rw, "h": rh},
        "image_size": {"w": img.width, "h": img.height},
        "saved_path": save_path,
        "bridge": False,
        "fallback": "backend",
    }
    return {
        "content": [
            {"type": "image", "data": base64.b64encode(png_bytes).decode("ascii"), "mimeType": "image/png"},
            {"type": "text", "text": json.dumps(meta, ensure_ascii=False)},
        ]
    }


def _call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "screen_info":
        return _text_result(
            {
                "monitors": wb.get_monitors(),
                "cursor_pos": list(wb.get_cursor_pos()),
                "active_window": wb.get_active_window(),
                "windows": wb.get_windows(),
            }
        )
    if name == "screenshot":
        return _capture_screenshot(args)
    if name == "mouse_move":
        x, y = int(args["x"]), int(args["y"])
        res = _bridge_call({"cmd": "move_cursor", "x": x, "y": y, "move_physical": True}, timeout=3.0)
        if res is not None and res.get("ok"):
            return _text_result({"ok": True, "pos": [x, y], "bridge": True})
        wb.move_pointer(x, y)
        return _text_result({"ok": True, "pos": [x, y], "bridge": False, "fallback": "backend"})
    if name == "mouse_click":
        x, y = int(args["x"]), int(args["y"])
        btn = str(args.get("button", "left"))
        clicks = int(args.get("clicks", 1))
        res = _bridge_call({"cmd": "mouse_click", "x": x, "y": y, "button": btn, "clicks": clicks}, timeout=5.0)
        if res is not None and res.get("ok"):
            res["bridge"] = True
            return _text_result(res)
        wb.click_pointer(x, y, button=btn, clicks=clicks)
        return _text_result({"ok": True, "x": x, "y": y, "button": btn, "clicks": clicks, "bridge": False, "fallback": "backend"})
    if name == "mouse_drag":
        x1, y1 = int(args["x1"]), int(args["y1"])
        x2, y2 = int(args["x2"]), int(args["y2"])
        btn = str(args.get("button", "left"))
        res = _bridge_call({"cmd": "mouse_drag", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "button": btn}, timeout=6.0)
        if res is not None and res.get("ok"):
            res["bridge"] = True
            return _text_result(res)
        wb.drag_pointer(x1, y1, x2, y2, button=btn)
        return _text_result({"ok": True, "bridge": False, "fallback": "backend"})
    if name == "mouse_scroll":
        x, y = int(args["x"]), int(args["y"])
        dy = int(args.get("dy", 0))
        dx = int(args.get("dx", 0))
        res = _bridge_call({"cmd": "mouse_scroll", "x": x, "y": y, "dy": dy, "dx": dx}, timeout=5.0)
        if res is not None and res.get("ok"):
            res["bridge"] = True
            return _text_result(res)
        wb.scroll_pointer(x, y, dy, dx=dx)
        return _text_result({"ok": True, "bridge": False, "fallback": "backend"})
    if name == "bridge_status":
        res = _bridge_call({"cmd": "status"}, timeout=3.0)
        if res is not None and res.get("ok"):
            return _text_result({"ok": True, "bridge": True, "port": _CACHED_PORT, "status": res.get("status")})
        return _text_result({"ok": True, "bridge": False, "port_file": str(PORT_FILE), "port_file_exists": PORT_FILE.exists()})
    if name == "type_text":
        wb.send_unicode_text(str(args["text"]), delay_ms=int(args.get("delay_ms", 4)))
        return _text_result({"ok": True, "length": len(str(args["text"]))})
    if name == "press_hotkey":
        wb.send_vk_hotkey(str(args["keys"]))
        return _text_result({"ok": True, "keys": str(args["keys"])})
    if name == "window_action":
        act = str(args["action"])
        target = str(args["target"])
        if act == "focus":
            ok = wb.focus_window(target)
        elif act == "close":
            ok = wb.close_window(target)
        else:
            ok = wb.show_window_state(target, act)
        return _text_result({"ok": ok, "action": act, "target": target})
    if name == "clipboard":
        act = str(args["action"])
        if act == "get":
            ok, text, err = wb.clipboard_get()
            return _text_result({"ok": ok, "text": text, "error": err})
        ok, err = wb.clipboard_set(str(args.get("text", "")))
        return _text_result({"ok": ok, "error": err})
    if name == "find_text":
        from agent import perception

        mons = wb.get_monitors()
        reg = args.get("region")
        if isinstance(reg, dict):
            rx, ry, rw, rh = int(reg["x"]), int(reg["y"]), max(1, int(reg["w"])), max(1, int(reg["h"]))
        else:
            mon_idx = args.get("monitor")
            if mon_idx is not None and 0 <= int(mon_idx) < len(mons):
                m = mons[int(mon_idx)]
            else:
                m = next((x for x in mons if x.get("focused")), mons[0])
            rx, ry, rw, rh = int(m["x"]), int(m["y"]), int(m["logical_w"]), int(m["logical_h"])
        img = wb.capture_region_mss(rx, ry, rw, rh)
        els = perception._collect_ocr_elements(img)
        query = str(args.get("query") or "").strip()
        hits = perception.match_elements(els, query)[:15] if query else els[:40]
        matches = [
            {
                "text": el.text,
                "x": rx + round(el.x * rw / 1000.0),
                "y": ry + round(el.y * rh / 1000.0),
                "box": [
                    rx + round(el.box[0] * rw / 1000.0),
                    ry + round(el.box[1] * rh / 1000.0),
                    rx + round(el.box[2] * rw / 1000.0),
                    ry + round(el.box[3] * rh / 1000.0),
                ],
            }
            for el in hits
        ]
        return _text_result({"ok": True, "region": {"x": rx, "y": ry, "w": rw, "h": rh}, "count": len(matches), "matches": matches})
    if name == "batch_actions":
        steps = list(args.get("actions") or [])[:30]
        raw_delay = args.get("delay_ms")
        if raw_delay is None:
            raw_delay = agent_config.load_config().get("batch_delay_ms", 40)
        step_delay = max(0, min(1000, int(raw_delay))) / 1000.0
        results: list[dict[str, Any]] = []
        for idx, step in enumerate(steps):
            sub_tool = str(step.get("tool") or "")
            sub_args = dict(step.get("args") or {})
            if sub_tool == "sleep":
                sec = max(0.0, min(5.0, float(sub_args.get("seconds", float(sub_args.get("ms", 100)) / 1000.0))))
                time.sleep(sec)
                results.append({"tool": "sleep", "ok": True, "seconds": sec})
            elif sub_tool in ("batch_actions", "screenshot", "find_text"):
                raise ValueError(f"Tool {sub_tool!r} cannot be nested inside batch_actions")
            else:
                res = _call_tool(sub_tool, sub_args)
                txt = res.get("content", [{}])[0].get("text", "{}")
                try:
                    parsed = json.loads(txt)
                except Exception:
                    parsed = {"text": txt}
                results.append({"tool": sub_tool, **parsed})
            if step_delay > 0 and idx + 1 < len(steps):
                time.sleep(step_delay)
        return _text_result({"ok": True, "executed": len(results), "results": results})
    raise ValueError(f"Unknown tool: {name}")


def _send(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _write_mcp_status(connected: bool, client_name: str, last_tool: str = "", connected_at: float = 0.0) -> None:
    try:
        cdir = agent_config.get_mcp_clients_dir()
        client_file = cdir / f"{os.getpid()}.json"
        if not connected:
            if client_file.exists():
                client_file.unlink()
            return
        cdir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        payload = {
            "pid": os.getpid(),
            "client": client_name,
            "last_tool": last_tool,
            "connected_at": connected_at or now,
            "last_seen": now,
        }
        tmp = client_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(client_file)
    except Exception:
        pass


def main() -> None:
    wb.enable_dpi_awareness()
    client_name = "MCP Client"
    last_tool = ""
    connected_at = time.time()
    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue

            req_id = req.get("id")
            method = req.get("method", "")
            params = req.get("params") or {}

            # Notifications have no id and expect no response.
            if req_id is None:
                continue

            try:
                if method == "initialize":
                    ci = params.get("clientInfo") or {}
                    if isinstance(ci, dict) and ci.get("name"):
                        ver = str(ci.get("version") or "").strip()
                        client_name = f"{ci['name']} {ver}".strip() if ver else str(ci["name"])
                    _write_mcp_status(True, client_name, last_tool, connected_at)
                    result: Any = {
                        "protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {"tools": {}, "prompts": {}},
                        "serverInfo": SERVER_INFO,
                    }
                elif method == "ping":
                    _write_mcp_status(True, client_name, last_tool, connected_at)
                    result = {}
                elif method == "tools/list":
                    _write_mcp_status(True, client_name, last_tool, connected_at)
                    result = {"tools": TOOLS}
                elif method == "prompts/list":
                    _write_mcp_status(True, client_name, last_tool, connected_at)
                    result = {"prompts": PROMPTS}
                elif method == "prompts/get":
                    _write_mcp_status(True, client_name, last_tool, connected_at)
                    pname = str(params.get("name") or "")
                    if pname != "desktop-control-guide":
                        raise ValueError(f"Unknown prompt: {pname}")
                    result = {
                        "description": PROMPTS[0]["description"],
                        "messages": [{"role": "user", "content": {"type": "text", "text": _DESKTOP_GUIDE_TEXT}}],
                    }
                elif method == "tools/call":
                    tool_name = str(params.get("name", ""))
                    tool_args = dict(params.get("arguments") or {})
                    last_tool = tool_name
                    _write_mcp_status(True, client_name, last_tool, connected_at)
                    result = _call_tool(tool_name, tool_args)
                else:
                    _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
                    continue

                _send({"jsonrpc": "2.0", "id": req_id, "result": result})
            except Exception as exc:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}], "isError": True},
                    }
                )
    finally:
        _write_mcp_status(False, client_name, last_tool)


if __name__ == "__main__":
    main()
