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
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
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


def _make_tray_icon(accent: str = "#38bdf8") -> QIcon:
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor("#090d16"))
    p.setPen(QPen(QColor(accent), 1.8))
    p.drawRoundedRect(1, 1, 30, 30, 8, 8)
    c = QColor(accent)
    p.setPen(QPen(c, 1.5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(16, 16), 8.5, 8.5)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(c)
    p.drawEllipse(QPointF(16, 16), 4.0, 4.0)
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
            user32.RegisterHotKey(hwnd, HOTKEY_TOGGLE_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x20)
            user32.RegisterHotKey(hwnd, HOTKEY_STOP_ID, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, ord("X"))
            user32.RegisterHotKey(hwnd, HOTKEY_PAUSE_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("P"))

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


class ZapTrailWindow(QWidget):
    """Short-lived bounding-box overlay drawing a glowing zap trail between two cursor points."""

    PAD = 14

    def __init__(self, state: "OverlayCoordinator") -> None:
        super().__init__()
        self._state = state
        self._hypr_configured = False
        self._x1 = 0.0
        self._y1 = 0.0
        self._x2 = 0.0
        self._y2 = 0.0
        self._life = 0.0
        self._box = (0, 0, 32, 32)

        self.setWindowTitle("kursor-ai-zap")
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

    def trigger(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._x1, self._y1, self._x2, self._y2 = x1, y1, x2, y2
        self._life = 1.0
        bx = int(min(x1, x2)) - self.PAD
        by = int(min(y1, y2)) - self.PAD
        bw = max(28, int(abs(x2 - x1)) + self.PAD * 2)
        bh = max(28, int(abs(y2 - y1)) + self.PAD * 2)
        self._box = (bx, by, bw, bh)
        self.setFixedSize(bw, bh)
        self.move(bx, by)
        if not self.isVisible():
            self.show()
            _set_hwnd_clickthrough(self, clickthrough=True, no_activate=True)
        if not IS_WINDOWS:
            if not self._hypr_configured:
                self._hypr_configured = True
                QTimer.singleShot(25, lambda: wb.configure_overlay_window(self.windowTitle(), *self._box))
            else:
                wb.configure_overlay_window(self.windowTitle(), *self._box)
        self.update()

    def step(self) -> bool:
        if self._life <= 0.0:
            if self.isVisible():
                self.hide()
            return False
        self._life = max(0.0, self._life - 0.10)
        if self._life <= 0.01 or self._state.capture_hidden or self._state.input_shield:
            self._life = 0.0
            if self.isVisible():
                self.hide()
            return False
        self.update()
        return True

    def paintEvent(self, event) -> None:
        if self._life <= 0.01 or self._state.capture_hidden or self._state.input_shield:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bx, by, _, _ = self._box
        p1 = QPointF(self._x1 - bx, self._y1 - by)
        p2 = QPointF(self._x2 - bx, self._y2 - by)

        glow = QColor(self._state.accent_color)
        glow.setAlphaF(0.42 * self._life)
        pen_glow = QPen(glow, 6.0 * self._life + 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_glow)
        painter.drawLine(p1, p2)

        core = QColor("#e0f2fe")
        core.setAlphaF(0.92 * self._life)
        pen_core = QPen(core, 2.2 * self._life + 0.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_core)
        painter.drawLine(p1, p2)


class BreathingDotIndicator(QWidget):
    """Tiny 44x44 breathing dot + ripple marker at the latest MCP snapped coordinate."""

    SIZE = 44
    HALF = 22

    def __init__(self, state: "OverlayCoordinator") -> None:
        super().__init__()
        self._state = state
        self._hypr_configured = False
        self._last_hypr_pos: tuple[int, int] | None = None

        self.setWindowTitle("kursor-ai-dot")
        self.setFixedSize(self.SIZE, self.SIZE)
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

    def _configure_hyprland(self) -> None:
        if IS_WINDOWS or self._hypr_configured:
            return
        self._hypr_configured = True
        tx = int(self._state.target_x) - self.HALF
        ty = int(self._state.target_y) - self.HALF
        wb.configure_overlay_window(self.windowTitle(), tx, ty, self.SIZE, self.SIZE)
        self._last_hypr_pos = (tx, ty)

    def sync(self) -> None:
        should_show = (
            not self._state.capture_hidden
            and not self._state.input_shield
            and self._state.cursor_visible
        )
        if not should_show:
            if self.isVisible():
                self.hide()
            return

        tx = int(self._state.target_x) - self.HALF
        ty = int(self._state.target_y) - self.HALF
        if self.x() != tx or self.y() != ty:
            self.move(tx, ty)
        if not self.isVisible():
            self.show()
            _set_hwnd_clickthrough(self, clickthrough=True, no_activate=True)
            if not IS_WINDOWS and not self._hypr_configured:
                QTimer.singleShot(60, self._configure_hyprland)
        elif not IS_WINDOWS and self._hypr_configured and self._last_hypr_pos != (tx, ty):
            self._last_hypr_pos = (tx, ty)
            wb.move_overlay_window(self.windowTitle(), tx, ty)
        self.update()

    def paintEvent(self, event) -> None:
        if self._state.capture_hidden or self._state.input_shield or not self._state.cursor_visible:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        center = QPointF(float(self.HALF), float(self.HALF))
        accent = QColor(self._state.accent_color)
        breath = 0.5 + 0.5 * math.sin(self._state.breath_phase)

        # Gentle breathing outer ripple ring
        ring_r = 7.0 + 7.5 * breath
        ring_col = QColor(accent)
        ring_col.setAlphaF(0.65 * (1.0 - 0.65 * breath))
        painter.setPen(QPen(ring_col, 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, ring_r, ring_r)

        # Extra action burst ripple on click/drag/scroll
        if self._state.ripple_life > 0.01:
            prog = 1.0 - self._state.ripple_life
            rad = 6.0 + 14.0 * prog
            rc = QColor(self._state.ripple_color)
            rc.setAlphaF(0.9 * self._state.ripple_life)
            painter.setPen(QPen(rc, 2.2))
            painter.drawEllipse(center, rad, rad)

        # Soft radial halo + breathing core dot
        grad = QRadialGradient(center, 10.0)
        halo = QColor(accent)
        halo.setAlphaF(0.45 + 0.25 * breath)
        grad.setColorAt(0.0, halo)
        grad.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(center, 10.0, 10.0)

        core_r = 3.6 + 1.2 * breath
        painter.setBrush(accent)
        painter.setPen(QPen(QColor("#070b14"), 1.2))
        painter.drawEllipse(center, core_r, core_r)


class OverlayCoordinator(QObject):
    """Coordinates zap trails, the breathing dot marker, Control Center, tray & hotkeys."""

    def __init__(self, app: QApplication, bridge: AgentBridge) -> None:
        super().__init__()
        self.app = app
        self.bridge = bridge
        self.config: dict[str, Any] = bridge.get_config()
        self.presets: dict[str, Any] = {}

        mons = wb.get_monitors()
        focused = next((m for m in mons if m.get("focused")), mons[0] if mons else None)
        ix = float(int(focused["x"]) + int(focused["logical_w"]) // 2) if focused else 960.0
        iy = float(int(focused["y"]) + int(focused["logical_h"]) // 2) if focused else 540.0

        self.target_x: float = ix
        self.target_y: float = iy
        self.breath_phase: float = 0.0
        self.ripple_life: float = 0.0
        self.ripple_color: str = "#38bdf8"
        self.capture_hidden: bool = False
        self.input_shield: bool = False
        self.cursor_dismissed: bool = False
        self.status: str = "idle"
        self.last_error: str = ""
        self._last_tray_accent: str = self.accent_color

        self.bus = EventSignalBus()
        self.bus.event_received.connect(self._on_event, Qt.ConnectionType.QueuedConnection)
        bridge.add_listener(self.bus.event_received.emit)

        self.zap_win = ZapTrailWindow(self)
        self.dot_indicator = BreathingDotIndicator(self)

        self.hotkey_win = HotkeyWindow(
            on_toggle=lambda: self.bridge.handle_command({"cmd": "ui", "action": "toggle"}),
            on_stop=lambda: self.bridge.handle_command({"cmd": "stop"}),
            on_pause=lambda: self.bridge.handle_command({"cmd": "toggle_pause"}),
        )

        self.tray = QSystemTrayIcon(_make_tray_icon(self.accent_color), app)
        self._init_tray()
        self.control_win = ControlWindow(self)

        self.tick_timer = QTimer(self)
        self.tick_timer.setInterval(33)
        self.tick_timer.timeout.connect(self._tick)
        self.tick_timer.start()

    @property
    def accent_color(self) -> str:
        return str(self.config.get("cursor_accent") or "#38bdf8")

    @property
    def cursor_visible(self) -> bool:
        return (not self.cursor_dismissed) and (bool(self.config.get("always_show_cursor", True)) or self.status != "idle")

    def open_control_center(self) -> None:
        self.control_win.load_from_config()
        self.control_win.show()
        self.control_win.raise_()
        self.control_win.activateWindow()

    def _init_tray(self) -> None:
        menu = QMenu()
        a_ctrl = QAction("Open Control Center", menu)
        a_ctrl.triggered.connect(self.open_control_center)
        a_toggle = QAction("Toggle / Panggil Marker (Ctrl+Alt+Space)", menu)
        a_toggle.triggered.connect(lambda: self.bridge.handle_command({"cmd": "ui", "action": "toggle"}))
        a_pause = QAction("Pause / Lanjut (Ctrl+Alt+P)", menu)
        a_pause.triggered.connect(lambda: self.bridge.handle_command({"cmd": "toggle_pause"}))
        a_stop = QAction("Emergency STOP (Ctrl+Shift+X)", menu)
        a_stop.triggered.connect(lambda: self.bridge.handle_command({"cmd": "stop"}))
        a_quit = QAction("Keluar", menu)
        a_quit.triggered.connect(self.quit_app)
        menu.addAction(a_ctrl)
        menu.addAction(a_toggle)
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

    def _sync_visuals(self) -> None:
        self.dot_indicator.sync()
        if self.cursor_visible and not self.capture_hidden and not self.input_shield:
            if not self.tick_timer.isActive():
                self.tick_timer.start()

    def dismiss_cursor(self) -> None:
        self.cursor_dismissed = True
        self._sync_visuals()
        self.tick_timer.stop()

    def send_prompt(self, text: str) -> None:
        self.last_error = ""
        self.bridge.handle_command({"cmd": "run", "prompt": text})

    def snap_cursor(self, gx: float, gy: float) -> None:
        self.target_x = float(gx)
        self.target_y = float(gy)
        self._sync_visuals()

    def _on_event(self, ev: dict[str, Any]) -> None:
        t = ev.get("type")
        if t == "init":
            if ev.get("config"):
                self.config = dict(ev["config"])
            if ev.get("presets"):
                self.presets = dict(ev["presets"])
            if ev.get("cursor"):
                self.snap_cursor(float(ev["cursor"]["x"]), float(ev["cursor"]["y"]))
            self.tray.setIcon(_make_tray_icon(self.accent_color))
            self._last_tray_accent = self.accent_color
            self._sync_visuals()
        elif t == "config_updated":
            if ev.get("config"):
                self.config = dict(ev["config"])
                if self.accent_color != self._last_tray_accent:
                    self._last_tray_accent = self.accent_color
                    self.tray.setIcon(_make_tray_icon(self.accent_color))
                self._sync_visuals()
                self.control_win.refresh_mcp_status()
        elif t == "models_status":
            self.control_win.update_models_status(ev)
        elif t == "model_auto_selected":
            self.config["model"] = ev.get("model", "")
            self.control_win.inp_model.setText(str(ev.get("model") or ""))
        elif t == "cursor_move":
            nx = float(ev.get("x", self.target_x))
            ny = float(ev.get("y", self.target_y))
            ox, oy = self.target_x, self.target_y
            self.target_x = nx
            self.target_y = ny
            if math.hypot(nx - ox, ny - oy) >= 10.0 and self.cursor_visible and not self.capture_hidden:
                self.zap_win.trigger(ox, oy, nx, ny)
            self._sync_visuals()
        elif t == "cursor_action":
            act = ev.get("action")
            btn = ev.get("button")
            self.ripple_color = "#f59e0b" if btn == "right" else ("#a78bfa" if act == "scroll" else self.accent_color)
            self.ripple_life = 1.0
            self._sync_visuals()
        elif t == "capture_hide":
            self.capture_hidden = bool(ev.get("hidden"))
            if self.capture_hidden:
                self.zap_win.hide()
            self._sync_visuals()
        elif t == "input_shield":
            self.input_shield = bool(ev.get("active"))
            if self.input_shield:
                self.zap_win.hide()
            self._sync_visuals()
        elif t == "agent_status":
            self.status = str(ev.get("status") or "idle")
            if self.status != "idle":
                self.cursor_dismissed = False
            if self.status == "idle":
                self.input_shield = False
            self._sync_visuals()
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
                    self._sync_visuals()
            elif act == "open":
                self.cursor_dismissed = False
                self.open_control_center()
                self._sync_visuals()
            elif act == "close":
                self.control_win.hide()
            elif act == "summon":
                self.cursor_dismissed = False
                self._sync_visuals()
            elif act == "quit":
                self.quit_app()

    def _tick(self) -> None:
        if self.capture_hidden or self.input_shield or not self.cursor_visible:
            if not self.zap_win.step():
                self.tick_timer.stop()
            return

        self.breath_phase = (self.breath_phase + 0.14) % (2.0 * math.pi)
        if self.ripple_life > 0.0:
            self.ripple_life = max(0.0, self.ripple_life - 0.10)
        self.zap_win.step()
        self.dot_indicator.sync()

    def quit_app(self) -> None:
        self.tick_timer.stop()
        self.hotkey_win.unregister()
        self.bridge.shutdown()
        self.zap_win.hide()
        self.dot_indicator.hide()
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
