---
name: cursor-ai-desktop
description: >-
  Control the user's desktop (screen inspection, screenshots, mouse clicks,
  drags, scrolling, typing, hotkeys, window management, and clipboard) using
  the cursor-ai-desktop MCP server. Use whenever the user asks to interact
  with GUI applications or click/type on their screen.
---

# Cursor AI Desktop (MCP)

Use the `cursor-ai-desktop` MCP server to observe and interact with the desktop directly.

## Core Workflow (Observe → Act → Verify)

1. **Inspect layout first (`screen_info`):**
   - Call `screen_info` to get `monitors`, `active_window`, `cursor_pos`, and open `windows`.
   - If the target window is not focused or is on another workspace, bring it up with `window_action(action="focus", target="<title_or_class_or_address>")`.
2. **Capture the screen (`screenshot`):**
   - Call `screenshot` (defaults to the focused monitor, `max_width: 1440`).
   - Read the returned PNG image (or `saved_path`) to locate the target UI element.
3. **Convert image coordinates to screen coordinates:**
   - `screenshot` returns `region: {x, y, w, h}` (logical screen coordinates) and `image_size: {w, h}` (the PNG dimensions after any downscaling).
   - Map a point `(ix, iy)` in the PNG to global screen coordinates `(sx, sy)` with:
     - `sx = region.x + round(ix * region.w / image_size.w)`
     - `sy = region.y + round(iy * region.h / image_size.h)`
   - If `region.w == image_size.w` and `region.x == 0, region.y == 0`, coordinates are 1:1.
4. **Perform the action:**
   - Use `mouse_click`, `mouse_drag`, `mouse_scroll`, `type_text`, or `press_hotkey`.
   - Before `type_text`, ensure the input field is focused (click it first or focus its window).
5. **Verify:**
   - Call `screenshot` (or `screen_info`) again after important actions to confirm the UI changed as expected before proceeding.

## Available MCP Tools

| Tool | Arguments | Purpose |
| :--- | :--- | :--- |
| `screen_info` | `{}` | List monitors, cursor position, active window, and open windows. |
| `screenshot` | `monitor?`, `region?`, `max_width?`, `save_path?` | Capture monitor or `{x, y, w, h}` region as PNG + metadata. |
| `mouse_move` | `x`, `y` | Move pointer to global `(x, y)`. |
| `mouse_click` | `x`, `y`, `button?`, `clicks?` | Click (`left`/`right`/`middle`, `1`–`3` clicks) at `(x, y)`. |
| `mouse_drag` | `x1`, `y1`, `x2`, `y2`, `button?` | Drag from `(x1, y1)` to `(x2, y2)`. |
| `mouse_scroll` | `x`, `y`, `dy?`, `dx?` | Scroll at `(x, y)` (`dy > 0` up, `dy < 0` down). |
| `type_text` | `text`, `delay_ms?` | Type text at current focus. |
| `press_hotkey` | `keys` | Press key or combo (e.g., `"ctrl+c"`, `"alt+tab"`, `"enter"`). |
| `window_action` | `action`, `target` | `focus`, `close`, `minimize`, `maximize`, or `restore` a window. |
| `clipboard` | `action`, `text?` | `get` or `set` clipboard text. |

## Practical Tips

- **Region captures:** For small or dense UIs, pass `region: {x, y, w, h}` from a window's `at` and `size` (from `screen_info`) to get a sharp 1:1 crop.
- **Hotkeys:** Supported modifier names include `ctrl`, `alt`, `shift`, `super`/`win`; join with `+` (e.g., `"ctrl+shift+t"`, `"super+1"`).
- **Fast scrolling on long lists:** Instead of repeating many small `mouse_scroll` calls, you can click inside a scrollable container and call `press_hotkey("pagedown")` or `press_hotkey("end")` (ensuring the target window is focused via `window_action(action="focus", ...)` if `restore_cursor` moves the mouse away).
- **Two cursors in screenshots / on screen:** If you see a **blue AI cursor** (`kursor-ai-cursor`), that marks the **latest coordinate of your own MCP action** (click, drag, or scroll)—do **not** confuse it with the user's real OS mouse cursor (which is snapped back to its original position when `restore_cursor` is enabled).
- **Linux/Wayland requirement:** Input tools (`mouse_click`, `type_text`, `press_hotkey`) require `ydotoold` to be running on the host (`systemctl --user start ydotool`). If an input tool errors with a socket message, ask the user to start `ydotoold`.
- **ydotool coordinate scaling (calibrate first!):** On some setups `mouse_move`/`mouse_click` land at a multiple of the requested coordinates (observed exactly 2×, with edge clamping — e.g. requesting `(500, 300)` puts the cursor at `(1001, 601)`). Before any GUI work, probe once: `mouse_move` to a known point, read back `cursor_pos` from `screen_info`, compute the scale factor, and send `requested / factor` as input coordinates. Screenshot→screen coordinate mapping is unaffected; only the input side is scaled.
- **Wheel strength:** `mouse_scroll` ticks are weak (~1-2% per unit of `dy` on a small list); use large `dy` values (e.g. `-150`) and verify progress with a screenshot.
- **Environment variables (if stripped by the host):** `mcp_server.py` auto-discovers `XDG_RUNTIME_DIR`, `WAYLAND_DISPLAY`, `HYPRLAND_INSTANCE_SIGNATURE`, `DISPLAY`, `DBUS_SESSION_BUS_ADDRESS`, and `YDOTOOL_SOCKET` at runtime. If your agent host/profile still needs explicit `env` entries in its config, run:
  ```bash
  python3 /home/evelofdex/Documents/Antigravity_things/creation-permanent/cursor-ai-agent-linux/print_env.py --format json   # or --format yaml / shell
  ```
  and write the returned values into your MCP server `env` config, then reconnect/restart the agent session.
- **Safety:** Do not click destructive actions (deleting files, submitting payments, sending messages) without confirming with the user first.
