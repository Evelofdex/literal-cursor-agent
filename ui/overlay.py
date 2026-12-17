from __future__ import annotations

import ctypes
import math
import sys
import time
from ctypes import wintypes
from typing import Any

from PySide6.QtCore import QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from agent import win32_backend as wb
from agent.bridge import AgentBridge
from ui.control_window import ControlWindow, apply_dark_fusion_palette

IS_WINDOWS = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

HOTKEY_TOGGLE_ID = 1001
HOTKEY_STOP_ID = 1002
HOTKEY_PAUSE_ID = 1003


def _set_hwnd_clickthrough(widget: QWidget, clickthrough: bool, no_activate: bool = True) -> None:
    if not IS_WINDOWS:
        return
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        ex = ctypes.c_ulong(user32.GetWindowLongW(hwnd, GWL_EXSTYLE)).value
        ex |= WS_EX_LAYERED | WS_EX_TOOLWINDOW
        if clickthrough:
            ex |= WS_EX_TRANSPARENT
        else:
            ex &= ~WS_EX_TRANSPARENT
        if no_activate:
            ex |= WS_EX_NOACTIVATE
        else:
            ex &= ~WS_EX_NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ctypes.c_long(ex & 0xFFFFFFFF))
    except Exception:
        pass


def _paint_pointer_arrow(painter: QPainter, x: float, y: float, fill_col: QColor, scale_factor: float = 1.0) -> None:
    painter.save()
    painter.translate(x, y)
    painter.scale(scale_factor, scale_factor)

    # Soft drop shadow
    painter.save()
    painter.translate(1.5, 2.0)
    shadow_path = QPainterPath()
    shadow_path.moveTo(0, 0)
    shadow_path.lineTo(3.2, 21.5)
    shadow_path.lineTo(8.2, 15.8)
    shadow_path.lineTo(14.0, 24.5)
    shadow_path.lineTo(16.8, 23.0)
    shadow_path.lineTo(11.2, 14.3)
    shadow_path.lineTo(19.2, 12.6)
    shadow_path.closeSubpath()
    painter.fillPath(shadow_path, QColor(0, 0, 0, 95))
    painter.restore()

    grad = QLinearGradient(0, 0, 18, 24)
    grad.setColorAt(0.0, fill_col.lighter(125))
    grad.setColorAt(1.0, fill_col)

    arrow = QPainterPath()
    arrow.moveTo(0, 0)
    arrow.lineTo(3.0, 21.0)
    arrow.lineTo(8.0, 15.2)
    arrow.lineTo(13.6, 23.8)
    arrow.lineTo(16.4, 22.3)
    arrow.lineTo(10.8, 13.7)
    arrow.lineTo(18.8, 12.0)
    arrow.closeSubpath()

    painter.fillPath(arrow, grad)
    pen = QPen(QColor("#070b14"), 1.6)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawPath(arrow)

    inner = QPainterPath()
    inner.moveTo(1.7, 2.5)
    inner.lineTo(3.9, 17.8)
    inner.lineTo(7.6, 13.6)
    inner.lineTo(15.2, 11.4)
    inner.closeSubpath()
    painter.setPen(QPen(QColor(255, 255, 255, 110), 0.9))
    painter.drawPath(inner)
    painter.restore()


def _make_tray_icon(accent: str = "#38bdf8") -> QIcon:
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor("#090d16"))
    p.setPen(QPen(QColor(accent), 1.6))
    p.drawRoundedRect(1, 1, 30, 30, 8, 8)
    _paint_pointer_arrow(p, 8, 5, QColor(accent), 0.9)
    p.end()
    return QIcon(pm)


class EventSignalBus(QObject):
    event_received = Signal(dict)


class HotkeyWindow(QWidget):
    """Hidden top-level message window receiving Windows 11 global RegisterHotKey events."""

    def __init__(self, on_toggle, on_stop, on_pause) -> None:
        super().__init__()
        self._on_toggle = on_toggle
        self._on_stop = on_stop
        self._on_pause = on_pause
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.resize(1, 1)
        if IS_WINDOWS:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            user32.RegisterHotKey(hwnd, HOTKEY_TOGGLE_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x20)  # Ctrl+Alt+Space
            user32.RegisterHotKey(hwnd, HOTKEY_STOP_ID, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, ord("X"))  # Ctrl+Shift+X
            user32.RegisterHotKey(hwnd, HOTKEY_PAUSE_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("P"))  # Ctrl+Alt+P

    def nativeEvent(self, eventType, message):
        if IS_WINDOWS and eventType == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                hk = int(msg.wParam)
                if hk == HOTKEY_TOGGLE_ID:
                    self._on_toggle()
                elif hk == HOTKEY_STOP_ID:
                    self._on_stop()
                elif hk == HOTKEY_PAUSE_ID:
                    self._on_pause()
                return True, 0
        return super().nativeEvent(eventType, message)

    def unregister(self) -> None:
        if IS_WINDOWS:
            try:
                hwnd = int(self.winId())
                user32 = ctypes.windll.user32
                for hk in (HOTKEY_TOGGLE_ID, HOTKEY_STOP_ID, HOTKEY_PAUSE_ID):
                    user32.UnregisterHotKey(hwnd, hk)
            except Exception:
                pass


class AiCursorIndicator(QWidget):
    """Tiny 32x32 click-through AI cursor widget that follows target coordinates without blocking the screen."""

    def __init__(self, state: "OverlayCoordinator") -> None:
        super().__init__()
        self._state = state
        self._hypr_configured = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("kursor-ai-cursor")
        self.setFixedSize(32, 32)

    def _configure_hyprland(self) -> None:
        if IS_WINDOWS or self._hypr_configured:
            return
        self._hypr_configured = True
        tx = int(self._state.render_x) - 2
        ty = int(self._state.render_y) - 2
        wb.configure_overlay_window(self.windowTitle(), tx, ty, 32, 32)
        self._last_hypr_pos = (tx, ty)
        self._last_hypr_move_ts = time.monotonic()

    def sync(self) -> None:
        should_show = (
            not self._state.capture_hidden
            and not self._state.input_shield
            and self._state.cursor_visible
        )
        if not should_show:
            if self.isVisible():
                self.hide()
                self._hypr_configured = False
            return

        tx = int(self._state.render_x) - 2
        ty = int(self._state.render_y) - 2
        self.move(tx, ty)
        if not self.isVisible():
            self.show()
            _set_hwnd_clickthrough(self, clickthrough=True, no_activate=True)
            if not IS_WINDOWS and not self._hypr_configured:
                QTimer.singleShot(60, self._configure_hyprland)
        elif not IS_WINDOWS and self._hypr_configured:
            last_pos = getattr(self, "_last_hypr_pos", None)
            now = time.monotonic()
            if last_pos != (tx, ty) and (now - getattr(self, "_last_hypr_move_ts", 0.0) >= 0.05 or not self._state.in_flight):
                self._last_hypr_pos = (tx, ty)
                self._last_hypr_move_ts = now
                wb.move_overlay_window(self.windowTitle(), tx, ty)
        self.update()

    def paintEvent(self, event) -> None:
        if self._state.capture_hidden or self._state.input_shield or not self._state.cursor_visible:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        accent = QColor(self._state.accent_color)

        if self._state.ripple_life > 0.01:
            prog = 1.0 - self._state.ripple_life
            rad = 4.0 + 11.0 * prog
            rc = QColor(self._state.ripple_color)
            rc.setAlphaF(0.85 * self._state.ripple_life)
            painter.setPen(QPen(rc, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(2.0, 2.0), rad, rad)

        _paint_pointer_arrow(painter, 2.0, 2.0, accent, 1.0)


class OverlayCoordinator(QObject):
    """Coordinates spring physics, the 32x32 AI cursor indicator, Control Center, tray & hotkeys."""

    def __init__(self, app: QApplication, bridge: AgentBridge) -> None:
        super().__init__()
        self.app = app
        self.bridge = bridge
        self.config: dict[str, Any] = bridge.get_config()
        self.presets: dict[str, Any] = {}

        mons = wb.get_monitors()
        self.monitors = mons
        self.virtual_bounds = self._calc_virtual_bounds(mons)
        focused = next((m for m in mons if m.get("focused")), mons[0] if mons else None)
        ix = float(int(focused["x"]) + int(focused["logical_w"]) // 2) if focused else 960.0
        iy = float(int(focused["y"]) + int(focused["logical_h"]) // 2) if focused else 540.0

        self.target_x: float = ix
        self.target_y: float = iy
        self.render_x: float = ix
        self.render_y: float = iy
        self.vel_x: float = 0.0
        self.vel_y: float = 0.0
        self.click_scale: float = 1.0
        self.in_flight: bool = False

        self.ripple_life: float = 0.0
        self.ripple_color: str = "#38bdf8"

        self.cursor_label: str = "Type here..."
        self.status: str = "idle"
        self.last_error: str = ""
        self.capture_hidden: bool = False
        self.input_shield: bool = False
        self.cursor_dismissed: bool = False

        self.bus = EventSignalBus()
        self.bus.event_received.connect(self._on_event, Qt.ConnectionType.QueuedConnection)
        bridge.add_listener(self.bus.event_received.emit)

        self.cursor_indicator = AiCursorIndicator(self)

        self.hotkey_win = HotkeyWindow(
            on_toggle=lambda: self.bridge.handle_command({"cmd": "ui", "action": "toggle"}),
            on_stop=lambda: self.bridge.handle_command({"cmd": "stop"}),
            on_pause=lambda: self.bridge.handle_command({"cmd": "toggle_pause"}),
        )

        self.tray = QSystemTrayIcon(_make_tray_icon(self.accent_color), app)
        self._init_tray()
        self.control_win = ControlWindow(self)

        self.label_reset_timer = QTimer(self)
        self.label_reset_timer.setSingleShot(True)
        self.label_reset_timer.timeout.connect(self._reset_idle_label)

        self.tick_timer = QTimer(self)
        self.tick_timer.setInterval(16)
        self.tick_timer.timeout.connect(self._tick)
        self.tick_timer.start()

        self._sync_cursor()

    @property
    def accent_color(self) -> str:
        return str(self.config.get("cursor_accent") or "#38bdf8")

    @property
    def show_trail(self) -> bool:
        return bool(self.config.get("show_trail", True))

    @property
    def is_busy(self) -> bool:
        return self.status in ("running", "paused")

    @property
    def cursor_visible(self) -> bool:
        return (not self.cursor_dismissed) and (
            bool(self.config.get("always_show_cursor", True)) or self.status != "idle"
        )

    def _calc_virtual_bounds(self, mons: list[dict[str, Any]]) -> tuple[int, int, int, int]:
        if not mons:
            return 0, 0, 1920, 1080
        x1 = min(int(m["x"]) for m in mons)
        y1 = min(int(m["y"]) for m in mons)
        x2 = max(int(m["x"]) + int(m["logical_w"]) for m in mons)
        y2 = max(int(m["y"]) + int(m["logical_h"]) for m in mons)
        return x1, y1, max(1, x2 - x1), max(1, y2 - y1)

    def open_control_center(self) -> None:
        self.control_win.load_from_config()
        self.control_win.show()
        self.control_win.raise_()
        self.control_win.activateWindow()

    def _init_tray(self) -> None:
        menu = QMenu()
        a_ctrl = QAction("Open Control Center", menu)
        a_ctrl.triggered.connect(self.open_control_center)
        a_toggle = QAction("Toggle / Panggil Kursor (Ctrl+Alt+Space)", menu)
        a_toggle.triggered.connect(lambda: self.bridge.handle_command({"cmd": "ui", "action": "toggle"}))
        a_demo = QAction("Demo Gerak Kursor", menu)
        a_demo.triggered.connect(lambda: self.bridge.handle_command({"cmd": "demo"}))
        a_pause = QAction("Pause / Lanjut (Ctrl+Alt+P)", menu)
        a_pause.triggered.connect(lambda: self.bridge.handle_command({"cmd": "toggle_pause"}))
        a_stop = QAction("Emergency STOP (Ctrl+Shift+X)", menu)
        a_stop.triggered.connect(lambda: self.bridge.handle_command({"cmd": "stop"}))
        a_quit = QAction("Keluar", menu)
        a_quit.triggered.connect(self.quit_app)
        menu.addAction(a_ctrl)
        menu.addAction(a_toggle)
        menu.addAction(a_demo)
        menu.addSeparator()
        menu.addAction(a_pause)
        menu.addAction(a_stop)
        menu.addSeparator()
        menu.addAction(a_quit)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("Kursor AI Agent (Ctrl+Alt+Space)")
        self.tray.activated.connect(
            lambda reason: self.bridge.handle_command({"cmd": "ui", "action": "toggle"})
            if reason == QSystemTrayIcon.ActivationReason.Trigger
            else None
        )
        self.tray.show()

    def _reset_idle_label(self) -> None:
        if self.status == "idle":
            self.cursor_label = "Type here..."

    def dismiss_cursor(self) -> None:
        self.cursor_dismissed = True
        self._sync_cursor()

    def send_prompt(self, prompt: str) -> None:
        self.cursor_dismissed = False
        self.last_error = ""
        self._sync_cursor()
        self.bridge.handle_command({"cmd": "ask", "prompt": prompt, "attach_screen": True})

    def snap_cursor(self, gx: float, gy: float) -> None:
        self.target_x = gx
        self.target_y = gy
        self.render_x = gx
        self.render_y = gy
        self.vel_x = 0.0
        self.vel_y = 0.0
        self._sync_cursor()

    def _sync_cursor(self) -> None:
        self.cursor_indicator.sync()

    def _on_event(self, ev: dict[str, Any]) -> None:
        t = str(ev.get("type") or "")
        if t == "init":
            if ev.get("config"):
                self.config = dict(ev["config"])
            if ev.get("presets"):
                self.presets = dict(ev["presets"])
            if ev.get("cursor"):
                self.snap_cursor(float(ev["cursor"]["x"]), float(ev["cursor"]["y"]))
            self.tray.setIcon(_make_tray_icon(self.accent_color))
            self._sync_cursor()
        elif t == "config_updated":
            if ev.get("config"):
                self.config = dict(ev["config"])
                self.tray.setIcon(_make_tray_icon(self.accent_color))
                self._sync_cursor()
                self.control_win.refresh_mcp_status()
        elif t == "models_status":
            self.control_win.update_models_status(ev)
        elif t == "model_auto_selected":
            self.config["model"] = ev.get("model", "")
            self.control_win.inp_model.setText(str(ev.get("model") or ""))
        elif t == "cursor_move":
            self.target_x = float(ev.get("x", self.target_x))
            self.target_y = float(ev.get("y", self.target_y))
            if ev.get("label"):
                self.cursor_label = str(ev["label"])
        elif t == "cursor_action":
            act = ev.get("action")
            btn = ev.get("button")
            self.ripple_color = "#f59e0b" if btn == "right" else ("#a78bfa" if act == "scroll" else self.accent_color)
            self.ripple_life = 1.0
            self.click_scale = 0.78
            self._sync_cursor()
        elif t == "cursor_status":
            if ev.get("label"):
                self.cursor_label = str(ev["label"])
        elif t == "capture_hide":
            self.capture_hidden = bool(ev.get("hidden"))
            self._sync_cursor()
        elif t == "input_shield":
            self.input_shield = bool(ev.get("active"))
            self._sync_cursor()
        elif t == "agent_status":
            self.status = str(ev.get("status") or "idle")
            if self.status != "idle":
                self.cursor_dismissed = False
            if ev.get("label"):
                self.cursor_label = str(ev["label"])
            if self.status == "idle":
                self.input_shield = False
                self.label_reset_timer.start(3500)
            else:
                self.label_reset_timer.stop()
            self._sync_cursor()
        elif t == "error":
            self.last_error = str(ev.get("text") or "")
        elif t == "ui_command":
            act = str(ev.get("action") or "toggle")
            if act == "toggle":
                if self.control_win.isVisible():
                    self.control_win.hide()
                else:
                    self.cursor_dismissed = False
                    self.open_control_center()
                    self._sync_cursor()
            elif act == "open":
                self.cursor_dismissed = False
                self.open_control_center()
                self._sync_cursor()
            elif act == "close":
                self.control_win.hide()
            elif act == "summon":
                self.cursor_dismissed = False
                self._sync_cursor()
            elif act == "quit":
                self.quit_app()

    def _tick(self) -> None:
        if self.capture_hidden or self.input_shield or not self.cursor_visible:
            return
        dirty = False
        dt = 0.016

        dx = self.target_x - self.render_x
        dy = self.target_y - self.render_y
        dist = math.hypot(dx, dy)
        if dist > 0.35 or math.hypot(self.vel_x, self.vel_y) > 0.35:
            stiffness = 220.0
            damping = 24.0
            ax = stiffness * dx - damping * self.vel_x
            ay = stiffness * dy - damping * self.vel_y
            self.vel_x += ax * dt
            self.vel_y += ay * dt
            self.render_x += self.vel_x * dt
            self.render_y += self.vel_y * dt
            self.in_flight = dist > 0.6
            dirty = True
        elif self.in_flight:
            self.render_x = self.target_x
            self.render_y = self.target_y
            self.vel_x = 0.0
            self.vel_y = 0.0
            self.in_flight = False
            dirty = True

        if abs(self.click_scale - 1.0) > 0.005:
            self.click_scale = 1.0 + (self.click_scale - 1.0) * 0.72
            dirty = True

        if self.ripple_life > 0.0:
            self.ripple_life = max(0.0, self.ripple_life - 0.08)
            dirty = True

        if dirty:
            self._sync_cursor()

    def quit_app(self) -> None:
        self.tick_timer.stop()
        self.hotkey_win.unregister()
        self.bridge.shutdown()
        self.cursor_indicator.hide()
        self.tray.hide()
        self.app.quit()


def run_overlay_app(start_dismissed: bool = False) -> int:
    wb.enable_dpi_awareness()
    app = QApplication(sys.argv)
    apply_dark_fusion_palette(app)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Kursor AI Agent")

    bridge = AgentBridge()
    coord = OverlayCoordinator(app, bridge)
    bridge.start()
    if start_dismissed:
        coord.dismiss_cursor()
    else:
        coord.open_control_center()

    return app.exec()
