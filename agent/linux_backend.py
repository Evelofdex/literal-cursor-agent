from __future__ import annotations

from functools import lru_cache
import io
import json
import os
import shutil
import socket
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

from PIL import Image


@lru_cache(maxsize=32)
def _which(bin_name: str) -> str | None:
    return shutil.which(bin_name)


def _is_socket(p: Path) -> bool:
    try:
        return stat.S_ISSOCK(p.stat().st_mode)
    except OSError:
        return False


_ENV_INITIALIZED = False
_CORE_ENV_VARS = ("XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")


def _ensure_wayland_env() -> None:
    """Auto-discover live Wayland/Hyprland/X11/DBus/ydotool env vars when stripped by an MCP runner."""
    global _ENV_INITIALIZED
    if _ENV_INITIALIZED and all(os.environ.get(k) for k in _CORE_ENV_VARS):
        return

    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if not os.environ.get("XDG_RUNTIME_DIR") and Path(runtime_dir).is_dir():
        os.environ["XDG_RUNTIME_DIR"] = runtime_dir
    rt = Path(runtime_dir)

    if not os.environ.get("WAYLAND_DISPLAY") and rt.is_dir():
        socks = sorted(
            (p for p in rt.glob("wayland-*") if not p.name.endswith(".lock") and _is_socket(p)),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if socks:
            os.environ["WAYLAND_DISPLAY"] = socks[0].name

    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        for base in (rt / "hypr", Path("/tmp/hypr")):
            if base.is_dir():
                insts = sorted(
                    (p.parent for p in base.glob("*/.socket.sock") if _is_socket(p)),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                if insts:
                    os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = insts[0].name
                    break

    if not os.environ.get("DISPLAY"):
        x11_dir = Path("/tmp/.X11-unix")
        if x11_dir.is_dir():
            xsocks = sorted(
                (p for p in x11_dir.glob("X*") if p.name[1:].isdigit() and _is_socket(p)),
                key=lambda p: int(p.name[1:]),
                reverse=True,
            )
            if xsocks:
                os.environ["DISPLAY"] = f":{xsocks[0].name[1:]}"

    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        bus = rt / "bus"
        if _is_socket(bus):
            os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"

    if not os.environ.get("YDOTOOL_SOCKET"):
        for cand in (rt / ".ydotool_socket", Path("/tmp/.ydotool_socket")):
            if _is_socket(cand):
                os.environ["YDOTOOL_SOCKET"] = str(cand)
                break

    _ENV_INITIALIZED = True


_ensure_wayland_env()

# Linux evdev KEY_* codes from /usr/include/linux/input-event-codes.h (for ydotool key)
LINUX_KEY_MAP: dict[str, int] = {
    "esc": 1,
    "escape": 1,
    "1": 2,
    "2": 3,
    "3": 4,
    "4": 5,
    "5": 6,
    "6": 7,
    "7": 8,
    "8": 9,
    "9": 10,
    "0": 11,
    "-": 12,
    "minus": 12,
    "=": 13,
    "equal": 13,
    "backspace": 14,
    "tab": 15,
    "q": 16,
    "w": 17,
    "e": 18,
    "r": 19,
    "t": 20,
    "y": 21,
    "u": 22,
    "i": 23,
    "o": 24,
    "p": 25,
    "[": 26,
    "]": 27,
    "enter": 28,
    "return": 28,
    "ctrl": 29,
    "control": 29,
    "lctrl": 29,
    "a": 30,
    "s": 31,
    "d": 32,
    "f": 33,
    "g": 34,
    "h": 35,
    "j": 36,
    "k": 37,
    "l": 38,
    ";": 39,
    "'": 40,
    "`": 41,
    "shift": 42,
    "lshift": 42,
    "\\": 43,
    "z": 44,
    "x": 45,
    "c": 46,
    "v": 47,
    "b": 48,
    "n": 49,
    "m": 50,
    ",": 51,
    ".": 52,
    "/": 53,
    "rshift": 54,
    "alt": 56,
    "menu": 56,
    "lalt": 56,
    "space": 57,
    "capslock": 58,
    "f1": 59,
    "f2": 60,
    "f3": 61,
    "f4": 62,
    "f5": 63,
    "f6": 64,
    "f7": 65,
    "f8": 66,
    "f9": 67,
    "f10": 68,
    "f11": 87,
    "f12": 88,
    "rctrl": 97,
    "ralt": 100,
    "home": 102,
    "up": 103,
    "pageup": 104,
    "prior": 104,
    "left": 105,
    "right": 106,
    "end": 107,
    "down": 108,
    "pagedown": 109,
    "next": 109,
    "insert": 110,
    "delete": 111,
    "del": 111,
    "win": 125,
    "super": 125,
    "meta": 125,
    "logo": 125,
    "printscreen": 99,
}

_MOD_NAMES = {"ctrl", "control", "lctrl", "rctrl", "alt", "menu", "lalt", "ralt", "shift", "lshift", "rshift", "win", "super", "meta", "logo"}


def _run_cmd(cmd: list[str], *, input_text: str | None = None, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    _ensure_wayland_env()
    return subprocess.run(
        cmd,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _lua_str(s: str) -> str:
    escaped = str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def _hypr_socket_request(cmd: str) -> str | None:
    """Send a command directly to Hyprland's UNIX socket, falling back to hyprctl."""
    _ensure_wayland_env()
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if sig:
        rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        for sock_path in (Path(rt) / "hypr" / sig / ".socket.sock", Path("/tmp/hypr") / sig / ".socket.sock"):
            if not _is_socket(sock_path):
                continue
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(2.0)
                    sock.sendall(cmd.encode("utf-8"))
                    chunks: list[bytes] = []
                    while True:
                        chunk = sock.recv(65536)
                        if not chunk:
                            break
                        chunks.append(chunk)
                    return b"".join(chunks).decode("utf-8", errors="replace")
            except OSError:
                continue

    if not _which("hyprctl"):
        return None
    if cmd.startswith("j/"):
        res = _run_cmd(["hyprctl", cmd[2:], "-j"], timeout=3.0)
    elif cmd.startswith("eval "):
        res = _run_cmd(["hyprctl", "eval", cmd[5:]], timeout=3.0)
    else:
        res = _run_cmd(["hyprctl", *cmd.split()], timeout=3.0)
    if res.returncode != 0:
        return None
    return res.stdout


def _hypr_eval(lua_expr: str) -> bool:
    res = _hypr_socket_request(f"eval {lua_expr}")
    if res is None:
        return False
    low = res.strip().lower()
    return not low.startswith(("err", "invalid", "unknown", "lua"))


def _hyprctl_json(subcmd: str) -> Any:
    raw = _hypr_socket_request(f"j/{subcmd}")
    if not raw or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def find_tesseract() -> str | None:
    return _which("tesseract")


def enable_dpi_awareness() -> None:
    # Qt6 + Wayland handles per-output fractional scaling natively.
    return None


def get_monitors() -> list[dict[str, Any]]:
    raw = _hyprctl_json("monitors")
    if isinstance(raw, list) and raw:
        monitors: list[dict[str, Any]] = []
        for idx, m in enumerate(raw):
            scale = float(m.get("scale") or 1.0)
            pw = max(1, int(m.get("width") or 1920))
            ph = max(1, int(m.get("height") or 1080))
            lw = max(1, round(pw / scale))
            lh = max(1, round(ph / scale))
            mx = int(m.get("x") or 0)
            my = int(m.get("y") or 0)
            res = m.get("reserved") or [0, 0, 0, 0]
            r_left, r_top, r_right, r_bottom = [int(v) for v in (list(res) + [0, 0, 0, 0])[:4]]
            ws_obj = m.get("activeWorkspace") or {}
            ws_name = str(ws_obj.get("name") or ws_obj.get("id") or "1")
            monitors.append(
                {
                    "id": int(m.get("id", idx)),
                    "name": str(m.get("name") or f"DP-{idx + 1}"),
                    "device_name": str(m.get("name") or f"DP-{idx + 1}"),
                    "x": mx,
                    "y": my,
                    "logical_w": lw,
                    "logical_h": lh,
                    "pixel_w": pw,
                    "pixel_h": ph,
                    "scale": scale,
                    "dpi_scale": scale,
                    "focused": bool(m.get("focused", False)),
                    "workspace": ws_name,
                    "work_left": mx + r_left,
                    "work_top": my + r_top,
                    "work_right": mx + lw - r_right,
                    "work_bottom": my + lh - r_bottom,
                }
            )
        if not any(m["focused"] for m in monitors):
            monitors[0]["focused"] = True
        return monitors

    return [
        {
            "id": 0,
            "name": "WAYLAND-1",
            "x": 0,
            "y": 0,
            "logical_w": 1920,
            "logical_h": 1080,
            "pixel_w": 1920,
            "pixel_h": 1080,
            "scale": 1.0,
            "dpi_scale": 1.0,
            "focused": True,
            "workspace": "1",
            "work_bottom": 1080,
        }
    ]


def get_virtual_bounds() -> tuple[int, int, int, int]:
    mons = get_monitors()
    min_x = min(m["x"] for m in mons)
    min_y = min(m["y"] for m in mons)
    max_x = max(m["x"] + m["logical_w"] for m in mons)
    max_y = max(m["y"] + m["logical_h"] for m in mons)
    return min_x, min_y, max(1, max_x - min_x), max(1, max_y - min_y)


def get_cursor_pos() -> tuple[int, int]:
    data = _hyprctl_json("cursorpos")
    if isinstance(data, dict) and "x" in data and "y" in data:
        return int(data["x"]), int(data["y"])
    if _which("hyprctl"):
        res = _run_cmd(["hyprctl", "cursorpos"], timeout=2.0)
        if res.returncode == 0 and "," in res.stdout:
            parts = res.stdout.strip().split(",")
            try:
                return int(float(parts[0].strip())), int(float(parts[1].strip()))
            except ValueError:
                pass
    return 0, 0


def _ensure_ydotool() -> None:
    if not _which("ydotool"):
        raise RuntimeError("ydotool is not installed")


def move_pointer(gx: int, gy: int) -> None:
    x, y = int(gx), int(gy)
    if _hypr_eval(f"hl.dispatch(hl.dsp.cursor.move({{ x = {x}, y = {y} }}))"):
        return
    _ensure_ydotool()
    res = _run_cmd(["ydotool", "mousemove", "--absolute", str(x), str(y)], timeout=3.0)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "ydotool mousemove failed (is ydotoold running?)")


def _button_codes(button: str) -> tuple[str, str, str]:
    b = (button or "left").strip().lower()
    if b == "right":
        return "0xC1", "0x41", "0x81"
    if b == "middle":
        return "0xC2", "0x42", "0x82"
    return "0xC0", "0x40", "0x80"


def click_pointer(gx: int, gy: int, button: str = "left", clicks: int = 1) -> None:
    move_pointer(gx, gy)
    time.sleep(0.02)
    _ensure_ydotool()
    click_hex, _, _ = _button_codes(button)
    repeat = max(1, int(clicks))
    res = _run_cmd(["ydotool", "click", "-r", str(repeat), click_hex], timeout=4.0)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "ydotool click failed (is ydotoold running?)")


def drag_pointer(gx1: int, gy1: int, gx2: int, gy2: int, button: str = "left") -> None:
    _ensure_ydotool()
    _, down_hex, up_hex = _button_codes(button)
    move_pointer(gx1, gy1)
    time.sleep(0.03)
    res_down = _run_cmd(["ydotool", "click", down_hex], timeout=3.0)
    if res_down.returncode != 0:
        raise RuntimeError(res_down.stderr.strip() or "ydotool mouse down failed")
    try:
        steps = 12
        for i in range(1, steps + 1):
            ix = round(gx1 + (gx2 - gx1) * (i / steps))
            iy = round(gy1 + (gy2 - gy1) * (i / steps))
            move_pointer(ix, iy)
            time.sleep(0.012)
    finally:
        _run_cmd(["ydotool", "click", up_hex], timeout=3.0)


_SCROLL_UINPUT: Any = None


def _get_scroll_uinput() -> Any:
    global _SCROLL_UINPUT
    if _SCROLL_UINPUT is not None:
        return _SCROLL_UINPUT
    from evdev import UInput, ecodes  # type: ignore

    _SCROLL_UINPUT = UInput({ecodes.EV_REL: [ecodes.REL_WHEEL, ecodes.REL_HWHEEL]}, name="kursor-ai-scroll")
    time.sleep(0.12)
    return _SCROLL_UINPUT


def scroll_pointer(gx: int, gy: int, dy: int, dx: int = 0) -> None:
    move_pointer(gx, gy)
    time.sleep(0.02)
    # Try persistent python-evdev UInput for true wheel events; fall back to Arrow keys.
    try:
        from evdev import ecodes  # type: ignore

        ui = _get_scroll_uinput()
        if dy:
            ui.write(ecodes.EV_REL, ecodes.REL_WHEEL, int(dy))
        if dx:
            ui.write(ecodes.EV_REL, ecodes.REL_HWHEEL, int(dx))
        ui.syn()
        return
    except Exception:
        pass

    if dy:
        key_name = "up" if dy > 0 else "down"
        for _ in range(min(10, abs(int(dy)))):
            send_vk_hotkey(key_name)
    if dx:
        key_name = "right" if dx > 0 else "left"
        for _ in range(min(10, abs(int(dx)))):
            send_vk_hotkey(key_name)


def parse_linux_hotkey_tokens(keys: str) -> tuple[list[int], list[int]]:
    parts = [p.strip() for p in (keys or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("Empty hotkey string")
    mods: list[int] = []
    main_keys: list[int] = []
    for p in parts:
        low = p.lower()
        kc = LINUX_KEY_MAP.get(low)
        if kc is None:
            raise ValueError(f"Unsupported hotkey token: {p!r}")
        if low in _MOD_NAMES:
            mods.append(kc)
        else:
            main_keys.append(kc)
    return mods, main_keys


def send_vk_hotkey(keys: str) -> None:
    _ensure_ydotool()
    mods, main_keys = parse_linux_hotkey_tokens(keys)
    seq: list[str] = []
    for m in mods:
        seq.append(f"{m}:1")
    for k in main_keys:
        seq.append(f"{k}:1")
        seq.append(f"{k}:0")
    for m in reversed(mods):
        seq.append(f"{m}:0")
    if not seq:
        return
    res = _run_cmd(["ydotool", "key", *seq], timeout=4.0)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "ydotool key failed (is ydotoold running?)")


def send_unicode_text(text: str, delay_ms: int = 4) -> None:
    if not text:
        return
    # ydotool type handles ASCII cleanly; for non-ASCII, paste via wl-copy + Ctrl+V
    if text.isascii() and _which("ydotool"):
        res = _run_cmd(
            ["ydotool", "type", "--key-delay", str(max(0, int(delay_ms))), "--file", "-"],
            input_text=text,
            timeout=max(5.0, len(text) * 0.05),
        )
        if res.returncode == 0:
            return
    ok, err = clipboard_set(text)
    if ok:
        time.sleep(0.03)
        send_vk_hotkey("ctrl+v")
        return
    raise RuntimeError(err or "Failed to type text on Wayland")


def clipboard_get() -> tuple[bool, str, str]:
    if _which("wl-paste"):
        res = _run_cmd(["wl-paste", "--no-newline"], timeout=3.0)
        if res.returncode == 0:
            return True, res.stdout, ""
        # Empty clipboard returns exit code 1 on wl-paste ("Nothing is copied")
        if "nothing is copied" in (res.stderr or "").lower():
            return True, "", ""
        return False, "", res.stderr.strip() or "wl-paste failed"
    if _which("xclip"):
        res = _run_cmd(["xclip", "-o", "-selection", "clipboard"], timeout=3.0)
        return (res.returncode == 0, res.stdout, res.stderr.strip())
    return False, "", "Neither wl-paste nor xclip is installed"


def clipboard_set(text: str) -> tuple[bool, str]:
    _ensure_wayland_env()
    if _which("wl-copy"):
        # wl-copy forks a background process keeping stdout/stderr open unless redirected to DEVNULL.
        proc = subprocess.Popen(
            ["wl-copy"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        assert proc.stdin is not None
        proc.stdin.write(str(text).encode("utf-8"))
        proc.stdin.close()
        time.sleep(0.05)
        return True, ""
    if _which("xclip"):
        res = _run_cmd(["xclip", "-i", "-selection", "clipboard"], input_text=str(text), timeout=3.0)
        if res.returncode == 0:
            return True, ""
        return False, res.stderr.strip() or "xclip failed"
    return False, "Neither wl-copy nor xclip is installed"


def _describe_hypr_client(c: dict[str, Any]) -> dict[str, Any]:
    ws_obj = c.get("workspace") or {}
    ws_name = str(ws_obj.get("name") or ws_obj.get("id") or "1")
    at = c.get("at") or [0, 0]
    size = c.get("size") or [0, 0]
    cls = str(c.get("class") or c.get("initialClass") or "unknown")
    return {
        "address": str(c.get("address") or ""),
        "pid": int(c.get("pid") or 0),
        "class": cls,
        "win_class": cls,
        "title": str(c.get("title") or "")[:120],
        "at": [int(at[0]), int(at[1])],
        "size": [int(size[0]), int(size[1])],
        "workspace": ws_name,
        "monitor": int(c.get("monitor") or 0),
        "visible_now": bool(c.get("mapped", True)) and not bool(c.get("hidden", False)),
        "floating": bool(c.get("floating", False)),
        "xwayland": bool(c.get("xwayland", False)),
    }


def get_windows(skip_own_pid: bool = True) -> list[dict[str, Any]]:
    raw = _hyprctl_json("clients")
    if not isinstance(raw, list):
        return []
    own_pid = os.getpid() if skip_own_pid else None
    wins: list[dict[str, Any]] = []
    for c in raw:
        if not isinstance(c, dict):
            continue
        if own_pid is not None and int(c.get("pid") or 0) == own_pid:
            continue
        info = _describe_hypr_client(c)
        if info["size"][0] <= 2 or info["size"][1] <= 2:
            continue
        wins.append(info)
    return wins


def get_active_window() -> dict[str, Any]:
    raw = _hyprctl_json("activewindow")
    if not isinstance(raw, dict) or not raw.get("address"):
        return {}
    return _describe_hypr_client(raw)


def _resolve_hypr_selector(target: str) -> str | None:
    s = (target or "").strip()
    if not s:
        return None
    low = s.lower()
    if low.startswith("address:") or low.startswith("0x"):
        addr = s.split(":", 1)[-1].strip()
        return f"address:{addr}"
    if low.startswith("class:"):
        return f"class:{s.split(':', 1)[1].strip()}"
    if low.startswith("title:"):
        return f"title:{s.split(':', 1)[1].strip()}"
    wins = get_windows()
    hit = next((w for w in wins if low in w["title"].lower() or low in w["class"].lower()), None)
    if hit and hit.get("address"):
        return f"address:{hit['address']}"
    return f"title:{s}"


def focus_window(target: str) -> bool:
    sel = _resolve_hypr_selector(target)
    if not sel:
        return False
    return _hypr_eval(f"hl.dispatch(hl.dsp.focus({{ window = {_lua_str(sel)} }}))")


def close_window(target: str) -> bool:
    sel = _resolve_hypr_selector(target)
    if not sel:
        return False
    return _hypr_eval(f"hl.dispatch(hl.dsp.window.close({{ window = {_lua_str(sel)} }}))")


def show_window_state(target: str, mode: str) -> bool:
    sel = _resolve_hypr_selector(target)
    if sel:
        _hypr_eval(f"hl.dispatch(hl.dsp.focus({{ window = {_lua_str(sel)} }}))")
    if mode == "maximize":
        return _hypr_eval('hl.dispatch(hl.dsp.window.fullscreen({ mode = "maximize" }))')
    if mode == "minimize":
        return _hypr_eval('hl.dispatch(hl.dsp.workspace.move({ workspace = "special:minimized", silent = true }))')
    return _hypr_eval('hl.dispatch(hl.dsp.window.fullscreen({ mode = "restore" }))')


def capture_region_mss(x: int, y: int, w: int, h: int) -> Image.Image:
    _ensure_wayland_env()
    width = max(1, int(w))
    height = max(1, int(h))
    if _which("grim"):
        geom = f"{int(x)},{int(y)} {width}x{height}"
        proc = subprocess.run(
            ["grim", "-g", geom, "-t", "ppm", "-"],
            capture_output=True,
            timeout=5.0,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            proc = subprocess.run(
                ["grim", "-g", geom, "-t", "png", "-"],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
        if proc.returncode == 0 and proc.stdout:
            return Image.open(io.BytesIO(proc.stdout)).convert("RGB")
        grim_err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        if not os.environ.get("DISPLAY"):
            raise RuntimeError(f"grim failed ({grim_err or 'unknown error'}) and DISPLAY is unset")
    import mss

    with mss.mss() as sct:
        shot = sct.grab({"left": int(x), "top": int(y), "width": width, "height": height})
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def launch_shell_or_app(command: str) -> None:
    subprocess.Popen(
        ["bash", "-lc", command],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


_OVERLAY_ADDR_CACHE: dict[str, str] = {}


def configure_overlay_window(title: str, x: int, y: int, w: int, h: int) -> None:
    """Float, pin, and position a transparent overlay window fullscreen on Hyprland."""
    raw = _hyprctl_json("clients")
    if not isinstance(raw, list):
        return
    own_pid = os.getpid()
    hit = next(
        (
            c
            for c in raw
            if isinstance(c, dict)
            and int(c.get("pid") or 0) == own_pid
            and str(c.get("title") or "") == title
            and c.get("address")
        ),
        None,
    )
    if not hit:
        return
    addr = str(hit["address"])
    _OVERLAY_ADDR_CACHE[title] = addr
    qsel = _lua_str(f"address:{addr}")
    lua_cmds: list[str] = []
    if not bool(hit.get("floating", False)):
        lua_cmds.append(f"hl.dispatch(hl.dsp.window.float({{ window = {qsel}, state = true }}))")
    if not bool(hit.get("pinned", False)):
        lua_cmds.append(f"hl.dispatch(hl.dsp.window.pin({{ window = {qsel} }}))")
    lua_cmds.append(f'hl.dispatch(hl.dsp.window.set_prop({{ window = {qsel}, prop = "border_size", value = 0 }}))')
    lua_cmds.append(f'hl.dispatch(hl.dsp.window.set_prop({{ window = {qsel}, prop = "no_shadow", value = 1 }}))')
    lua_cmds.append(f'hl.dispatch(hl.dsp.window.set_prop({{ window = {qsel}, prop = "no_blur", value = 1 }}))')
    lua_cmds.append(f"hl.dispatch(hl.dsp.window.resize({{ x = {max(1, int(w))}, y = {max(1, int(h))}, window = {qsel} }}))")
    lua_cmds.append(f"hl.dispatch(hl.dsp.window.move({{ x = {int(x)}, y = {int(y)}, absolute = true, window = {qsel} }}))")
    _hypr_eval("; ".join(lua_cmds))


def move_overlay_window(title: str, x: int, y: int) -> None:
    """Move a floating Hyprland overlay window to global coordinates (x, y)."""
    addr = _OVERLAY_ADDR_CACHE.get(title)
    if not addr:
        raw = _hyprctl_json("clients")
        if not isinstance(raw, list):
            return
        own_pid = os.getpid()
        hit = next(
            (
                c
                for c in raw
                if isinstance(c, dict)
                and int(c.get("pid") or 0) == own_pid
                and str(c.get("title") or "") == title
                and c.get("address")
            ),
            None,
        )
        if not hit:
            return
        addr = str(hit["address"])
        _OVERLAY_ADDR_CACHE[title] = addr
    qsel = _lua_str(f"address:{addr}")
    _hypr_eval(f"hl.dispatch(hl.dsp.window.move({{ x = {int(x)}, y = {int(y)}, absolute = true, window = {qsel} }}))")
