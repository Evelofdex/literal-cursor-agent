# Cursor AI Agent (Linux / Hyprland / Wayland) — Full Documentation

## 1. Architecture Overview

`cursor-ai-agent-linux` is a desktop automation agent and MCP server designed natively for **Arch Linux / Hyprland / Wayland** (with Sway and X11 fallbacks). It supports two operating modes:

1. **API Key / Provider Mode (Standalone):**
   - `run.py` starts `AgentBridge` (TCP + `DesktopController` + `AgentRunner`) and the PySide6 UI (`ControlWindow` + `AiCursorIndicator` + tray icon).
   - User prompts are sent to `AgentRunner`, which runs an observe → act → verify loop against OpenAI-compatible vision endpoints (`9router`, `openrouter`, `openai`, `ollama`, `gemini`).
2. **MCP Mode (External Agent Control — No API Key Required):**
   - External AI hosts (Antigravity, Hermes, Claude Desktop, Cursor, etc.) spawn `mcp_server.py` over **stdio JSON-RPC 2.0**.
   - `mcp_server.py` exposes 12 desktop tools and 1 built-in prompt (`desktop-control-guide`).
   - When the GUI/bridge (`./start.sh`) is running, pointer and screenshot tools route through `AgentBridge` via `PORT_FILE` so the `32×32` `AiCursorIndicator` follows MCP actions, `capture_hide` hides it during screenshots, and `restore_cursor` snaps the user's real cursor back. When headless, `mcp_server.py` calls `agent/linux_backend.py` directly.

```text
External Agent (Hermes / Antigravity / Claude)
   │  stdio JSON-RPC (tools/call, prompts/get)
   ▼
mcp_server.py  ──(TCP via PORT_FILE if UI running)──▶  AgentBridge (agent/bridge.py)
   │                                                        │
   │ (direct fallback if headless)                          ├─▶ DesktopController (agent/desktop.py)
   ▼                                                        └─▶ OverlayCoordinator (ui/overlay.py)
agent/linux_backend.py                                            ├─ ControlWindow (ui/control_window.py)
   ├─ Hyprland AF_UNIX .socket.sock / hyprctl                     └─ AiCursorIndicator (32x32 overlay)
   ├─ grim (-t ppm / -t png)
   ├─ ydotool / evdev UInput
   └─ wl-copy / wl-paste
```

---

## 2. Top-Level Files & Launchers

| File | Purpose |
| :--- | :--- |
| `run.py` | Main entrypoint (`main()`, `parse_args()`, `_run_headless()`, `_probe_existing_instance()`). Probes `PORT_FILE` to avoid duplicate instances unless `--force` is passed; launches either headless `AgentBridge` (`--headless`) or `run_overlay_app()` (`--tray` starts with Control Center closed). |
| `cli.py` | CLI client (`send_command()`, `build_command_payload()`) communicating with the running `AgentBridge` TCP port. Supports `status`, `ask "<prompt>"`, `pause`, `halt`, `toggle`, `open`, `close`, `summon`, `move X Y`, `quit`. |
| `mcp_server.py` | Zero-extra-dependency stdio MCP server (`2024-11-05`). Implements `initialize`, `ping`, `tools/list`, `tools/call`, `prompts/list`, and `prompts/get`, plus per-PID client heartbeat files in `mcp_clients/<pid>.json`. |
| `print_env.py` | Standalone helper (`collect_env()`) that runs `_ensure_wayland_env()` and prints `XDG_RUNTIME_DIR`, `WAYLAND_DISPLAY`, `HYPRLAND_INSTANCE_SIGNATURE`, `DISPLAY`, `DBUS_SESSION_BUS_ADDRESS`, and `YDOTOOL_SOCKET` in `json`, `yaml`, or `shell` format for MCP hosts that strip subprocess env vars. |
| `start.sh` | Primary launcher. Supports foreground mode (default) or `--detach` / `-d` (`setsid` background execution logging to `~/.cache/cursor-ai-agent/app.log`). Starts `ydotoold` if not already running and stops only the `ydotoold` instance it started on exit. |
| `install.sh` | Checks system binaries (`python3`, `grim`, `hyprctl`, `ydotool`, `ydotoold`, `wl-copy`, `wl-paste`, `tesseract`), creates `.venv`, and installs `requirements.txt`. |
| `cursor-ai.sh` | Wrapper script forwarding arguments to `.venv/bin/python cli.py "$@"`. |
| `requirements.txt` | Python dependencies: `PySide6>=6.6.0`, `mss>=9.0.0`, `Pillow>=10.0.0`, `numpy>=1.26.0`, `evdev>=1.7.0`. |
| `mcp_config.example.json` | Example `mcpServers` JSON snippet pointing to `mcp_server.py`. |
| `SKILL.md` | Agent skill guide documenting the `cursor-ai-desktop` MCP workflow, screenshot coordinate-mapping formula, `print_env.py`, and fast scrolling tips. |
| `README.md` | Original project overview and usage guide. |

---

## 3. `mcp_server.py` — Tools & Prompts Reference

### Tools (`TOOLS`)
- `screen_info`: Returns `monitors`, `cursor_pos`, `active_window`, and open `windows`.
- `screenshot`: Captures a monitor or `{x, y, w, h}` `region` (downscaled to `max_width`, default `1440`, with `BILINEAR` + PNG `compress_level=1`), saves to `save_path` (`/tmp/cursor-ai-mcp-shot.png`), and returns both an MCP `image` content block and JSON metadata (`region`, `image_size`, `saved_path`).
- `mouse_move`: Moves pointer to `(x, y)`.
- `mouse_click`: Clicks `(x, y)` (`button`: `left`/`right`/`middle`, `clicks`: `1`–`3`).
- `mouse_drag`: Drags from `(x1, y1)` to `(x2, y2)`.
- `mouse_scroll`: Scrolls at `(x, y)` by `dy` / `dx`.
- `type_text`: Types text at current focus (`delay_ms`).
- `press_hotkey`: Presses key or combo (e.g., `"ctrl+c"`, `"alt+tab"`, `"enter"`, `"pagedown"`).
- `window_action`: `focus`, `close`, `minimize`, `maximize`, or `restore` a window by title, class, or address.
- `clipboard`: `get` or `set` clipboard text.
- `find_text`: Runs Tesseract OCR (`perception._collect_ocr_elements()`) on a monitor or `region` and returns matching text items with global `(x, y)` centers and bounding boxes.
- `batch_actions`: Executes up to 30 desktop actions (including `sleep`) sequentially in one `tools/call` round-trip.

### Prompts (`PROMPTS`)
- `desktop-control-guide`: Served via `prompts/list` and `prompts/get` so any MCP client can load coordinate-mapping and desktop-control best practices directly from the server.

---

## 4. `agent/` Modules

### `agent/config.py`
- **XDG paths:** `get_config_dir()` uses `$XDG_CONFIG_HOME/cursor-ai-agent` (default `~/.config/cursor-ai-agent`). `CONFIG_PATH` is `config.json`.
- **Config persistence:** `load_config()` and `save_config()` manage `DEFAULT_CONFIG` (`provider`, `control_mode`, `base_url`, `api_key`, `model`, `vision_enabled`, `som_enabled`, `max_steps`, `restore_cursor`, `glide_ms`, `always_show_cursor`, `cursor_accent`, `screenshot_width`, `ui_theme`, `ui_font_scale`, `ui_scale`) and `PROVIDER_PRESETS` (`9router`, `openrouter`, `openai`, `ollama`, `gemini`).
- **Multi-client MCP status:** `get_mcp_clients_dir()` (`mcp_clients/`) stores per-PID JSON files. `read_mcp_status()` checks `_pid_alive(pid)`, prunes dead PIDs, and returns `{"connected", "count", "clients", "client", "pid", "last_tool", "last_seen"}`.

### `agent/linux_backend.py`
Native Linux backend with Hyprland as the primary fast path plus Sway and X11 fallbacks:
- **Env & binary caching:** `_ensure_wayland_env()` auto-discovers `XDG_RUNTIME_DIR`, `WAYLAND_DISPLAY`, `HYPRLAND_INSTANCE_SIGNATURE`, `DISPLAY`, `DBUS_SESSION_BUS_ADDRESS`, and `YDOTOOL_SOCKET` when stripped by an MCP runner. `_which()` caches `shutil.which` lookups with `@lru_cache`.
- **Hyprland IPC:** `_hypr_socket_request()` talks directly to `$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket.sock` over `AF_UNIX` (falling back to `hyprctl` CLI). `_hypr_eval()` executes Hyprland `v0.57.1` `hl.dispatch(hl.dsp.*)` Lua commands with `_lua_str()` escaping.
- **Monitors, cursor & windows:** `get_monitors()`, `get_virtual_bounds()`, `get_cursor_pos()`, `get_windows()`, `get_active_window()`, `focus_window()`, `close_window()`, `show_window_state()` (Hyprland primary, with Sway `swaymsg` and X11 `xrandr`/`xdotool`/`wmctrl` fallbacks).
- **Pointer & keyboard:**
  - `move_pointer()` uses `hl.dsp.cursor.move` (Hyprland), `ydotool mousemove --absolute` (Wayland), or `xdotool`.
  - `click_pointer()` and `drag_pointer()` use `ydotool click` (`0xC0`/`0x40`/`0x80` masks) with `xdotool` fallback.
  - `scroll_pointer()` uses a persistent `evdev.UInput` (`_get_scroll_uinput()`) for `REL_WHEEL`/`REL_HWHEEL`, falling back to arrow keys.
  - `send_vk_hotkey()` maps key tokens (`LINUX_KEY_MAP`) to `evdev` `KEY_*` codes via `ydotool key`.
  - `send_unicode_text()` uses `ydotool type --file -` for ASCII, `wtype` for non-ASCII if installed, or `wl-copy` + `ctrl+v`.
- **Capture & clipboard:** `capture_region_mss()` prefers `grim -t ppm -` (fast uncompressed PPM, `-t png -` fallback) and falls back to `mss` on X11. `clipboard_get()` / `clipboard_set()` use `wl-paste` / `wl-copy` (`DEVNULL` pipes so backgrounded `wl-copy` doesn't block) with `xclip` fallback.
- **Overlay window positioning:** `configure_overlay_window()` floats, pins, removes borders/shadows/blur, resizes, and positions `AiCursorIndicator`; `move_overlay_window()` updates its coordinates via Hyprland's socket.

### `agent/desktop.py`
- `ScreenshotMeta` & `_draw_coord_grid()`: Captures monitor screenshots and draws optional coordinate grids.
- `DesktopController`: Separates the virtual AI cursor (`ai_cursor_x`, `ai_cursor_y`) from the physical OS pointer.
  - `move_ai_cursor()` animates Bézier steps when `glide_ms > 0` or jumps immediately when `glide_ms == 0`.
  - `click()`, `drag()`, `scroll()` use `overlay_input_shield()` (hides `AiCursorIndicator` during synthetic input) and `physical_cursor_shield()` (snapshots `get_cursor_pos()` and restores your real mouse afterward when `restore_cursor=True`).
  - `_capture_monitor_image()` and `scan_and_capture()` hide the overlay (`capture_hide`), capture the screen, and optionally run `perception.scan_ui_elements()` + `draw_som_marks()`.
- `CloneDesktopProxy`: Shares locks with a parent `DesktopController` while remapping events to `clone_move` / `clone_action` for parallel Swarm clones.

### `agent/bridge.py`
- `AgentBridge`: Runs a local TCP server (`PORT_FILE` at `$XDG_RUNTIME_DIR/cursor-ai-agent.port`) handling newline-delimited JSON commands in per-client daemon threads (`_handle_client()`).
- Handles `status`, `save_config`, `check_models`, `move_cursor`, `mouse_click`, `mouse_drag`, `mouse_scroll`, `screenshot`, `run`, `toggle_pause`, `stop`, and `ui` (`toggle`, `open`, `close`, `summon`, `quit`).

### `agent/llm.py`
- OpenAI-compatible HTTP client (`list_models()`, `chat_completion()`, `pick_default_model()`, `_parse_sse_chat_completion()`, `_extract_fallback_tool_calls()`, `_strip_images_from_messages()`, `format_connection_error()`).

### `agent/perception.py`
- `UiElement`, `_collect_ocr_elements()` (Tesseract TSV parsing), `_merge_and_dedup()`, `scan_ui_elements()`, `draw_som_marks()`, `match_elements()`.

### `agent/tools.py`
- `TOOL_SCHEMAS` and `ToolExecutor`: Defines and runs standalone agent tools (`see_screen`, `click_element`, `find_text`, `cursor_move`, `cursor_click`, `cursor_drag`, `cursor_scroll`, `type_text`, `press_hotkey`, `run_shell` via `bash -lc`, `clipboard`, `window_action`, `open_url` via `xdg-open`, `wait_seconds`, `spawn_clones`, `packet_tracer_build`, `packet_tracer_configure`).

### `agent/runner.py`
- `AgentRunner`: Multi-step vision/tool-calling loop with pause/stop gates, image pruning (`_prune_old_images()`), 9router auto-failover across models, Swarm clone execution (`_run_clones()`), and trace logging to `$XDG_CACHE_HOME/cursor-ai-agent/trace.log`.

### `agent/packet_tracer.py`
- Automation helpers for Cisco Packet Tracer (`.pka` / topology building, device/cable placement, port selection, and IOS CLI scripting).

---

## 5. `ui/` Modules

### `ui/control_window.py`
- `THEME_PALETTES` (`blue`, `dark`, `light`) and `apply_app_palette(app, theme, accent)` (Fusion palette).
- `ControlWindow(QWidget)`: Main Control Center inside a `QScrollArea` with a pinned footer (`Hide to Tray`, `Save & Apply`):
  - **API Key / Provider** mode: Provider buttons (`9router`, `openrouter`, `openai`, `ollama`, `gemini`), Base URL, API Key (with Show/Hide), Model list + `Check Models`, and direct `Run` prompt bar.
  - **MCP (External Agent)** mode: Live multi-agent connection box (`_mcp_timer` paused when hidden, cached rendering), copyable `mcp_config.json`, and copyable prompt.
  - **Display & Theme** card: `Theme` (`Blue` / `Dark` / `Light`), `Font` scale (`85%`–`160%`), and `UI Scale` (`80%`–`150%`, scaling internal widgets without resizing tiled windows).
  - **Cursor** bar: Accent color swatches and `Restore Mouse: ON/OFF`.

### `ui/overlay.py`
- `_paint_pointer_arrow()` & `_make_tray_icon()`: Custom `QPainter` vector arrow cursor and tray icon.
- `AiCursorIndicator(QWidget)`: `32×32` px frameless, translucent, click-through overlay that tracks the AI cursor coordinates on Hyprland (`configure_overlay_window` / `move_overlay_window`) and draws click ripples while hiding during `capture_hidden` / `input_shield`.
- `OverlayCoordinator(QObject)`: Connects `AgentBridge` events (`EventSignalBus`) to `ControlWindow`, `AiCursorIndicator`, `QSystemTrayIcon`, and the 16ms spring-damper `_tick()` timer (auto-stopped when settled).
- `run_overlay_app()`: Bootstraps `QApplication`, palette, `AgentBridge`, and `OverlayCoordinator`.

---

## 6. `tests/` Files

- `tests/test_agent.py`: Unit test suite (25 tests) covering `TestRepoSyntaxAndCLI`, `TestConfig` (`XDG_CONFIG_HOME`), `TestLinuxBackendHelpers`, `TestPerception`, `TestDesktopController`, `TestPacketTracer`, `TestLLMAndRunnerFailover`, `TestBridgeTcpRoundtrip`, and `TestSettingsAndConnectionErrors`.
- `tests/mcp_playground.html`: Self-contained HTML/CSS/JS benchmark page (`Start`-locked, live completion timer, `Reset All`) testing 9 checks across 6 cards: Mouse Clicks (left, double, right), Exact Phrase (`agent-sync-42`), Mid-Scroll Seek (`Target #23`), Pointer Drag & Drop, Moving Targets (`SLOW` → `MEDIUM`), and Ordered Sequence (`1 → 2 → 3`).
