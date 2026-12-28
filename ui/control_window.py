from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from agent import config as agent_config

THEME_PALETTES: dict[str, dict[str, str]] = {
    "blue": {
        "window": "#0b101d",
        "card": "#111827",
        "surface": "#090d16",
        "border": "#1e293b",
        "input_border": "#334155",
        "btn_bg": "#1e293b",
        "btn_hover": "#334155",
        "text": "#f8fafc",
        "muted": "#94a3b8",
        "code": "#cbd5e1",
        "ok_bg": "rgba(6, 78, 59, 170)",
        "ok_text": "#34d399",
        "ok_border": "#10b981",
        "err_text": "#f87171",
        "primary_text": "#090d16",
    },
    "dark": {
        "window": "#121214",
        "card": "#1a1a1f",
        "surface": "#0f0f12",
        "border": "#27272f",
        "input_border": "#3f3f4a",
        "btn_bg": "#27272f",
        "btn_hover": "#3a3a45",
        "text": "#f4f4f5",
        "muted": "#a1a1aa",
        "code": "#d4d4d8",
        "ok_bg": "rgba(6, 78, 59, 170)",
        "ok_text": "#34d399",
        "ok_border": "#10b981",
        "err_text": "#f87171",
        "primary_text": "#090d16",
    },
    "light": {
        "window": "#f1f5f9",
        "card": "#ffffff",
        "surface": "#f8fafc",
        "border": "#cbd5e1",
        "input_border": "#94a3b8",
        "btn_bg": "#e2e8f0",
        "btn_hover": "#cbd5e1",
        "text": "#0f172a",
        "muted": "#475569",
        "code": "#1e293b",
        "ok_bg": "#d1fae5",
        "ok_text": "#047857",
        "ok_border": "#10b981",
        "err_text": "#dc2626",
        "primary_text": "#090d16",
    },
}


def apply_app_palette(app: QApplication, theme: str = "blue", accent: str = "#38bdf8") -> None:
    """Apply Fusion palette matching the selected theme (blue, dark, or light)."""
    t = THEME_PALETTES.get(theme, THEME_PALETTES["blue"])
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(t["window"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(t["text"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(t["surface"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(t["card"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(t["card"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(t["text"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(t["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(t["btn_bg"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(t["text"]))
    pal.setColor(QPalette.ColorRole.BrightText, QColor(t["text"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(accent))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(t["primary_text"]))
    app.setPalette(pal)


# Backwards-compatible alias
def apply_dark_fusion_palette(app: QApplication) -> None:
    apply_app_palette(app, "blue")


class ControlWindow(QWidget):
    """Standalone Control Center with API Key vs MCP mode, theme, font scale, and UI scale."""

    PROVIDERS = ("9router", "openrouter", "openai", "ollama", "gemini")
    THEMES = (("blue", "Blue"), ("dark", "Dark"), ("light", "Light"))
    ACCENTS = ("#38bdf8", "#34d399", "#a78bfa", "#f59e0b", "#fb7185", "#64748b")

    def __init__(self, coordinator: Any) -> None:
        super().__init__()
        self._coord = coordinator
        self._draft_keys: dict[str, str] = {}
        self._current_provider = "9router"
        self._selected_accent = "#38bdf8"
        self._restore_val = True
        self._show_key = False
        self._mode = "api"
        self._theme = "blue"
        self._font_scale = 1.0
        self._ui_scale = 1.0
        self._batch_delay_ms = 40
        self._glide_ms = 110
        self._last_mcp_render_key: Any = None
        self._models_state: str = "idle"  # idle | ok | err

        self.setWindowTitle("Cursor AI Agent — Control Center")
        self.setMinimumSize(460, 480)
        self.resize(560, 660)

        self._build_ui()
        self.load_from_config()

        self._mcp_timer = QTimer(self)
        self._mcp_timer.setInterval(1500)
        self._mcp_timer.timeout.connect(self.refresh_mcp_status)
        self.refresh_mcp_status()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_mcp_status()
        if not self._mcp_timer.isActive():
            self._mcp_timer.start()

    def hideEvent(self, event) -> None:
        self._mcp_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        # Hide to tray instead of destroying the window so it can always be reopened.
        event.ignore()
        self.hide()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        # Header
        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.lbl_title = QLabel("Cursor AI Agent", self)
        self.lbl_sub = QLabel("Choose how the desktop agent is powered", self)
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_sub)
        hdr.addLayout(title_col, 1)

        self.lbl_header_badge = QLabel("API Mode", self)
        self.lbl_header_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hdr.addWidget(self.lbl_header_badge)
        outer.addLayout(hdr)

        # Segmented Mode Switcher (API Key vs MCP)
        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        self.btn_mode_api = QPushButton("API Key / Provider", self)
        self.btn_mode_api.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_api.clicked.connect(lambda: self._set_mode("api"))

        self.btn_mode_mcp = QPushButton("MCP (External Agent)", self)
        self.btn_mode_mcp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_mcp.clicked.connect(lambda: self._set_mode("mcp"))

        mode_row.addWidget(self.btn_mode_api, 1)
        mode_row.addWidget(self.btn_mode_mcp, 1)
        outer.addLayout(mode_row)

        # Scrollable body so large font/UI scales remain accessible on small screens
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("scrollBody")
        root = QVBoxLayout(body)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(10)

        # Stacked Content
        self.stack = QStackedWidget(body)
        root.addWidget(self.stack)

        # ---- Page 0: API Key / Provider ----
        api_page = QFrame(body)
        api_page.setObjectName("panelCard")
        api_lay = QVBoxLayout(api_page)
        api_lay.setContentsMargins(14, 14, 14, 14)
        api_lay.setSpacing(8)

        self._section_lbls: list[QLabel] = []
        api_lay.addWidget(self._section_lbl("Provider"))
        prov_row = QHBoxLayout()
        prov_row.setSpacing(6)
        self._prov_btns: dict[str, QPushButton] = {}
        for p in self.PROVIDERS:
            btn = QPushButton(p, api_page)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, name=p: self._select_provider(name))
            prov_row.addWidget(btn, 1)
            self._prov_btns[p] = btn
        api_lay.addLayout(prov_row)

        api_lay.addWidget(self._section_lbl("Base URL"))
        self.inp_base_url = QLineEdit(api_page)
        api_lay.addWidget(self.inp_base_url)

        api_lay.addWidget(self._section_lbl("API Key"))
        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self.inp_api_key = QLineEdit(api_page)
        self.inp_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.inp_api_key.setPlaceholderText("Enter API Key...")
        key_row.addWidget(self.inp_api_key, 1)
        self.btn_toggle_key = QPushButton("Show", api_page)
        self.btn_toggle_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_key.clicked.connect(self._toggle_key_vis)
        key_row.addWidget(self.btn_toggle_key)
        api_lay.addLayout(key_row)

        mod_hdr = QHBoxLayout()
        mod_hdr.addWidget(self._section_lbl("Model (leave blank = auto)"), 1)
        self.btn_check_models = QPushButton("Check Models", api_page)
        self.btn_check_models.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_models.clicked.connect(self._check_models)
        mod_hdr.addWidget(self.btn_check_models)
        api_lay.addLayout(mod_hdr)

        self.inp_model = QLineEdit(api_page)
        self.inp_model.setPlaceholderText("Auto (or type / pick from list below)")
        api_lay.addWidget(self.inp_model)

        self.lbl_models_info = QLabel("Click 'Check Models' to test connection and list models.", api_page)
        self.lbl_models_info.setWordWrap(True)
        api_lay.addWidget(self.lbl_models_info)

        self.lst_models = QListWidget(api_page)
        self.lst_models.setMaximumHeight(96)
        self.lst_models.hide()
        self.lst_models.itemClicked.connect(lambda item: self.inp_model.setText(item.text()))
        api_lay.addWidget(self.lst_models)

        run_row = QHBoxLayout()
        run_row.setSpacing(6)
        self.inp_prompt = QLineEdit(api_page)
        self.inp_prompt.setPlaceholderText("Run a task directly with the AI cursor...")
        self.inp_prompt.returnPressed.connect(self._run_prompt)
        run_row.addWidget(self.inp_prompt, 1)
        self.btn_run_prompt = QPushButton("Run", api_page)
        self.btn_run_prompt.setObjectName("btnPrimary")
        self.btn_run_prompt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run_prompt.clicked.connect(self._run_prompt)
        run_row.addWidget(self.btn_run_prompt)
        api_lay.addLayout(run_row)

        self.stack.addWidget(api_page)

        # ---- Page 1: MCP (External Agent) ----
        mcp_page = QFrame(body)
        mcp_page.setObjectName("panelCard")
        mcp_lay = QVBoxLayout(mcp_page)
        mcp_lay.setContentsMargins(14, 14, 14, 14)
        mcp_lay.setSpacing(8)

        self.lbl_mcp_status = QLabel("○ Waiting for MCP client...", mcp_page)
        self.lbl_mcp_status.setWordWrap(True)
        mcp_lay.addWidget(self.lbl_mcp_status)

        mcp_server_path = str(Path(__file__).resolve().parent.parent / "mcp_server.py")
        self._mcp_config_snippet = json.dumps(
            {
                "mcpServers": {
                    "cursor-ai-desktop": {
                        "command": sys.executable,
                        "args": [mcp_server_path],
                    }
                }
            },
            indent=2,
        )
        self._mcp_prompt_snippet = (
            "Connect to the cursor-ai-desktop MCP server and use screen_info, "
            "screenshot, mouse_click, mouse_drag, mouse_scroll, type_text, "
            "press_hotkey, window_action, and clipboard to inspect and control my desktop."
        )

        mcp_lay.addWidget(self._section_lbl("1. Add this to your agent's mcp_config.json (no API key needed):"))
        self.lbl_cfg = QLabel(self._mcp_config_snippet, mcp_page)
        self.lbl_cfg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_cfg.setWordWrap(True)
        mcp_lay.addWidget(self.lbl_cfg)

        self.btn_copy_cfg = QPushButton("Copy MCP Config", mcp_page)
        self.btn_copy_cfg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_cfg.clicked.connect(self._copy_mcp_config)
        mcp_lay.addWidget(self.btn_copy_cfg)

        mcp_lay.addWidget(self._section_lbl("2. Tell any AI agent (Antigravity, Claude, Cursor, etc.):"))
        self.lbl_prompt_box = QLabel(f'"{self._mcp_prompt_snippet}"', mcp_page)
        self.lbl_prompt_box.setWordWrap(True)
        self.lbl_prompt_box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        mcp_lay.addWidget(self.lbl_prompt_box)

        self.btn_copy_prompt = QPushButton("Copy Agent Prompt", mcp_page)
        self.btn_copy_prompt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_prompt.clicked.connect(self._copy_mcp_prompt)
        mcp_lay.addWidget(self.btn_copy_prompt)

        batch_row = QHBoxLayout()
        batch_row.setSpacing(6)
        batch_row.addWidget(self._section_lbl("Batch Actions Delay:"))
        self.btn_batch_dec = QPushButton("−", mcp_page)
        self.btn_batch_dec.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_batch_dec.clicked.connect(lambda: self._step_batch_delay(-10))
        self.lbl_batch_val = QLabel("40 ms", mcp_page)
        self.lbl_batch_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_batch_inc = QPushButton("+", mcp_page)
        self.btn_batch_inc.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_batch_inc.clicked.connect(lambda: self._step_batch_delay(10))
        self.btn_batch_zero = QPushButton("0 ms", mcp_page)
        self.btn_batch_zero.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_batch_zero.clicked.connect(lambda: self._set_batch_delay(0))
        batch_row.addStretch(1)
        batch_row.addWidget(self.btn_batch_zero)
        batch_row.addWidget(self.btn_batch_dec)
        batch_row.addWidget(self.lbl_batch_val)
        batch_row.addWidget(self.btn_batch_inc)
        mcp_lay.addLayout(batch_row)

        self.lbl_batch_hint = QLabel(
            "Jeda antar langkah saat agen menjalankan batch_actions (default bila agen tidak mengisi delay_ms).\n"
            "• Makin kecil (0–20 ms): eksekusi jauh lebih cepat, cocok untuk UI responsif. Risiko: klik/ketik bisa kelewat atau urutan tab/form belum siap.\n"
            "• Makin besar (60–150+ ms): lebih stabil untuk aplikasi berat, animasi, atau emulator (Waydroid/Android). Risiko: total waktu eksekusi lebih lama.",
            mcp_page,
        )
        self.lbl_batch_hint.setWordWrap(True)
        mcp_lay.addWidget(self.lbl_batch_hint)

        glide_row = QHBoxLayout()
        glide_row.setSpacing(6)
        glide_row.addWidget(self._section_lbl("Cursor Glide:"))
        self.btn_glide_zero = QPushButton("0 ms", mcp_page)
        self.btn_glide_zero.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_glide_zero.clicked.connect(lambda: self._set_glide_ms(0))
        self.btn_glide_dec = QPushButton("−", mcp_page)
        self.btn_glide_dec.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_glide_dec.clicked.connect(lambda: self._step_glide_ms(-10))
        self.lbl_glide_val = QLabel("110 ms", mcp_page)
        self.lbl_glide_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_glide_inc = QPushButton("+", mcp_page)
        self.btn_glide_inc.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_glide_inc.clicked.connect(lambda: self._step_glide_ms(10))
        glide_row.addStretch(1)
        glide_row.addWidget(self.btn_glide_zero)
        glide_row.addWidget(self.btn_glide_dec)
        glide_row.addWidget(self.lbl_glide_val)
        glide_row.addWidget(self.btn_glide_inc)
        mcp_lay.addLayout(glide_row)

        self.lbl_glide_hint = QLabel(
            "Durasi animasi gerak kursor AI sebelum klik/drag/scroll.\n"
            "• 0 ms (instan): klik jauh lebih cepat (~50–80 ms vs ~250 ms). Risiko: kursor AI langsung lompat tanpa animasi.\n"
            "• 80–150 ms: gerakan kursor terlihat mulus dan mudah diikuti mata. Risiko: menambah jeda di setiap aksi MCP.",
            mcp_page,
        )
        self.lbl_glide_hint.setWordWrap(True)
        mcp_lay.addWidget(self.lbl_glide_hint)

        self.stack.addWidget(mcp_page)

        # ---- Display & Theme Settings Card ----
        disp_card = QFrame(body)
        disp_card.setObjectName("panelCard")
        disp_lay = QVBoxLayout(disp_card)
        disp_lay.setContentsMargins(12, 10, 12, 10)
        disp_lay.setSpacing(8)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(6)
        theme_row.addWidget(self._section_lbl("Theme:"))
        self._theme_btns: dict[str, QPushButton] = {}
        for tid, tlabel in self.THEMES:
            tb = QPushButton(tlabel, disp_card)
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.clicked.connect(lambda _=False, name=tid: self._select_theme(name))
            theme_row.addWidget(tb, 1)
            self._theme_btns[tid] = tb
        disp_lay.addLayout(theme_row)

        scale_row = QHBoxLayout()
        scale_row.setSpacing(6)
        scale_row.addWidget(self._section_lbl("Font:"))
        self.btn_font_dec = QPushButton("−", disp_card)
        self.btn_font_dec.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_font_dec.clicked.connect(lambda: self._step_font_scale(-0.05))
        self.lbl_font_val = QLabel("100%", disp_card)
        self.lbl_font_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_font_inc = QPushButton("+", disp_card)
        self.btn_font_inc.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_font_inc.clicked.connect(lambda: self._step_font_scale(0.05))
        scale_row.addWidget(self.btn_font_dec)
        scale_row.addWidget(self.lbl_font_val)
        scale_row.addWidget(self.btn_font_inc)

        scale_row.addStretch(1)
        scale_row.addWidget(self._section_lbl("UI Scale:"))
        self.btn_ui_dec = QPushButton("−", disp_card)
        self.btn_ui_dec.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ui_dec.clicked.connect(lambda: self._step_ui_scale(-0.10))
        self.lbl_ui_val = QLabel("100%", disp_card)
        self.lbl_ui_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_ui_inc = QPushButton("+", disp_card)
        self.btn_ui_inc.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ui_inc.clicked.connect(lambda: self._step_ui_scale(0.10))
        scale_row.addWidget(self.btn_ui_dec)
        scale_row.addWidget(self.lbl_ui_val)
        scale_row.addWidget(self.btn_ui_inc)
        disp_lay.addLayout(scale_row)
        root.addWidget(disp_card)

        # ---- Cursor preferences bar ----
        pref_card = QFrame(body)
        pref_card.setObjectName("panelCard")
        pref_lay = QHBoxLayout(pref_card)
        pref_lay.setContentsMargins(12, 10, 12, 10)
        pref_lay.setSpacing(8)

        pref_lay.addWidget(self._section_lbl("Cursor:"))
        self._swatch_btns: dict[str, QPushButton] = {}
        for col_hex in self.ACCENTS:
            sb = QPushButton("", pref_card)
            sb.setCursor(Qt.CursorShape.PointingHandCursor)
            sb.clicked.connect(lambda _=False, ch=col_hex: self._pick_accent(ch))
            pref_lay.addWidget(sb)
            self._swatch_btns[col_hex] = sb

        pref_lay.addStretch(1)
        self.btn_restore = QPushButton("Restore Mouse: ON", pref_card)
        self.btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_restore.clicked.connect(self._toggle_restore)
        pref_lay.addWidget(self.btn_restore)
        root.addWidget(pref_card)

        root.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # Footer buttons
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.btn_hide = QPushButton("Hide to Tray", self)
        self.btn_hide.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_hide.clicked.connect(self.hide)
        footer.addWidget(self.btn_hide, 1)

        self.btn_save = QPushButton("Save & Apply", self)
        self.btn_save.setObjectName("btnPrimary")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.clicked.connect(self.save_to_config)
        footer.addWidget(self.btn_save, 2)
        outer.addLayout(footer)

    def _section_lbl(self, text: str) -> QLabel:
        lb = QLabel(text, self)
        self._section_lbls.append(lb)
        return lb

    def _persist_ui_prefs(self) -> None:
        prefs = {
            "control_mode": self._mode,
            "ui_theme": self._theme,
            "ui_font_scale": self._font_scale,
            "ui_scale": self._ui_scale,
            "cursor_accent": self._selected_accent,
            "restore_cursor": self._restore_val,
            "batch_delay_ms": self._batch_delay_ms,
            "glide_ms": self._glide_ms,
        }
        self._coord.bridge.handle_command({"cmd": "save_config", "config": prefs})

    def _set_mode(self, mode: str, persist: bool = True) -> None:
        self._mode = "mcp" if mode == "mcp" else "api"
        self.stack.setCurrentIndex(1 if self._mode == "mcp" else 0)
        self._last_mcp_render_key = None
        self._apply_styles()
        self.refresh_mcp_status()
        if persist:
            self._persist_ui_prefs()

    def _select_theme(self, theme: str) -> None:
        self._theme = theme if theme in THEME_PALETTES else "blue"
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_app_palette(app, self._theme, self._selected_accent)
        self._last_mcp_render_key = None
        self._apply_styles()
        self.refresh_mcp_status()
        self._persist_ui_prefs()

    def _step_font_scale(self, delta: float) -> None:
        self._font_scale = max(0.85, min(1.60, round(self._font_scale + delta, 2)))
        self._apply_styles()
        self._persist_ui_prefs()

    def _step_ui_scale(self, delta: float) -> None:
        self._ui_scale = max(0.80, min(1.50, round(self._ui_scale + delta, 2)))
        self._apply_styles()
        self._persist_ui_prefs()

    def _step_batch_delay(self, delta: int) -> None:
        self._batch_delay_ms = max(0, min(1000, int(self._batch_delay_ms) + delta))
        self._apply_styles()
        self._persist_ui_prefs()

    def _set_batch_delay(self, value: int) -> None:
        self._batch_delay_ms = max(0, min(1000, int(value)))
        self._apply_styles()
        self._persist_ui_prefs()

    def _step_glide_ms(self, delta: int) -> None:
        self._glide_ms = max(0, min(500, int(self._glide_ms) + delta))
        self._apply_styles()
        self._persist_ui_prefs()

    def _set_glide_ms(self, value: int) -> None:
        self._glide_ms = max(0, min(500, int(value)))
        self._apply_styles()
        self._persist_ui_prefs()

    def _select_provider(self, prov: str) -> None:
        self._draft_keys[self._current_provider] = self.inp_api_key.text()
        self._current_provider = prov
        preset = agent_config.PROVIDER_PRESETS.get(prov, {})
        self.inp_base_url.setText(preset.get("base_url", ""))
        saved_prov = str(self._coord.config.get("provider") or "")
        if prov in self._draft_keys:
            self.inp_api_key.setText(self._draft_keys[prov])
        elif prov == saved_prov:
            self.inp_api_key.setText(str(self._coord.config.get("api_key") or ""))
        else:
            self.inp_api_key.setText(preset.get("default_key", ""))
        self.lst_models.clear()
        self.lst_models.hide()
        self._models_state = "idle"
        self.lbl_models_info.setText("Click 'Check Models' to test connection and list models.")
        self._apply_styles()

    def _toggle_key_vis(self) -> None:
        self._show_key = not self._show_key
        self.inp_api_key.setEchoMode(QLineEdit.EchoMode.Normal if self._show_key else QLineEdit.EchoMode.Password)
        self.btn_toggle_key.setText("Hide" if self._show_key else "Show")

    def _pick_accent(self, col_hex: str) -> None:
        self._selected_accent = col_hex
        self._apply_styles()
        self._persist_ui_prefs()

    def _toggle_restore(self) -> None:
        self._restore_val = not self._restore_val
        self.btn_restore.setText(f"Restore Mouse: {'ON' if self._restore_val else 'OFF'}")
        self._persist_ui_prefs()

    def _check_models(self) -> None:
        self._models_state = "idle"
        self.lbl_models_info.setText("Checking models...")
        self._apply_styles()
        self._coord.bridge.handle_command(
            {
                "cmd": "check_models",
                "provider": self._current_provider,
                "base_url": self.inp_base_url.text().strip(),
                "api_key": self.inp_api_key.text().strip(),
            }
        )

    def update_models_status(self, ev: dict[str, Any]) -> None:
        self.lst_models.clear()
        if ev.get("ok"):
            models = [str(m) for m in (ev.get("models") or [])][:40]
            if models:
                self.lst_models.addItems(models)
                self.lst_models.show()
            else:
                self.lst_models.hide()
            self._models_state = "ok"
            self.lbl_models_info.setText(f"{len(models)} models available at {ev.get('base_url', '')}")
        else:
            self.lst_models.hide()
            self._models_state = "err"
            self.lbl_models_info.setText(f"Offline: {ev.get('error', '')}")
        self._apply_styles()

    def _run_prompt(self) -> None:
        txt = self.inp_prompt.text().strip()
        if not txt:
            return
        self.save_to_config()
        self.inp_prompt.clear()
        self._coord.send_prompt(txt)

    def _copy_mcp_config(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._mcp_config_snippet)
        self.btn_copy_cfg.setText("Copied!")
        QTimer.singleShot(1400, lambda: self.btn_copy_cfg.setText("Copy MCP Config"))

    def _copy_mcp_prompt(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._mcp_prompt_snippet)
        self.btn_copy_prompt.setText("Copied!")
        QTimer.singleShot(1400, lambda: self.btn_copy_prompt.setText("Copy Agent Prompt"))

    def refresh_mcp_status(self) -> None:
        st = agent_config.read_mcp_status()
        clients = list(st.get("clients") or [])
        count = int(st.get("count") or len(clients))
        client_sig = tuple((c.get("pid"), c.get("client"), c.get("last_tool")) for c in clients)
        render_key = (bool(st.get("connected")), count, client_sig, self._mode, self._current_provider, self._theme, self._font_scale)
        if render_key == self._last_mcp_render_key:
            return
        self._last_mcp_render_key = render_key

        t = THEME_PALETTES.get(self._theme, THEME_PALETTES["blue"])
        fs = max(9, round(11 * self._font_scale))
        fs_lg = max(10, round(12 * self._font_scale))

        if st.get("connected") and count > 0:
            lines = [f"● {count} MCP Agent{'s' if count != 1 else ''} Connected:"]
            for c in clients:
                cname = c.get("client") or "MCP Client"
                cpid = c.get("pid")
                ctool = c.get("last_tool")
                extra = f" • {ctool}" if ctool else ""
                lines.append(f"  • {cname} (pid {cpid}{extra})")
            self.lbl_mcp_status.setText("\n".join(lines))
            self.lbl_mcp_status.setStyleSheet(
                f"background: {t['ok_bg']}; color: {t['ok_text']}; border: 1px solid {t['ok_border']}; "
                f"border-radius: 8px; padding: 8px 10px; font-size: {fs_lg}px; font-weight: 600;"
            )
            if self._mode == "mcp":
                self.lbl_header_badge.setText(f"● MCP ({count})")
                self.lbl_header_badge.setStyleSheet(
                    f"background: {t['ok_bg']}; color: {t['ok_text']}; border: 1px solid {t['ok_border']}; "
                    f"border-radius: 10px; padding: 4px 10px; font-size: {fs}px; font-weight: 700;"
                )
        else:
            self.lbl_mcp_status.setText("○ 0 MCP Agents Connected (waiting...)")
            self.lbl_mcp_status.setStyleSheet(
                f"background: {t['surface']}; color: {t['code']}; border: 1px solid {t['input_border']}; "
                f"border-radius: 8px; padding: 8px 10px; font-size: {fs_lg}px; font-weight: 600;"
            )
            if self._mode == "mcp":
                self.lbl_header_badge.setText("○ MCP (0)")
                self.lbl_header_badge.setStyleSheet(
                    f"background: {t['btn_bg']}; color: {t['code']}; border: 1px solid {t['input_border']}; "
                    f"border-radius: 10px; padding: 4px 10px; font-size: {fs}px; font-weight: 600;"
                )
        if self._mode == "api":
            self.lbl_header_badge.setText(f"API • {self._current_provider}")
            self.lbl_header_badge.setStyleSheet(
                f"background: {t['btn_bg']}; color: {self._selected_accent}; border: 1px solid {t['input_border']}; "
                f"border-radius: 10px; padding: 4px 10px; font-size: {fs}px; font-weight: 600;"
            )

    def load_from_config(self) -> None:
        cfg = self._coord.config
        self._current_provider = str(cfg.get("provider") or "9router")
        if self._current_provider not in self.PROVIDERS:
            self._current_provider = "9router"
        cur_key = str(cfg.get("api_key") or "")
        self._draft_keys = {self._current_provider: cur_key}
        self.inp_base_url.setText(str(cfg.get("base_url") or ""))
        self.inp_api_key.setText(cur_key)
        self.inp_model.setText(str(cfg.get("model") or ""))
        self._selected_accent = str(cfg.get("cursor_accent") or "#38bdf8")
        self._restore_val = bool(cfg.get("restore_cursor", True))
        self.btn_restore.setText(f"Restore Mouse: {'ON' if self._restore_val else 'OFF'}")
        theme = str(cfg.get("ui_theme") or "blue")
        self._theme = theme if theme in THEME_PALETTES else "blue"
        self._font_scale = max(0.85, min(1.60, float(cfg.get("ui_font_scale") or 1.0)))
        self._ui_scale = max(0.80, min(1.50, float(cfg.get("ui_scale") or 1.0)))
        self._batch_delay_ms = max(0, min(1000, int(cfg.get("batch_delay_ms", 40))))
        self._glide_ms = max(0, min(500, int(cfg.get("glide_ms", 110))))

        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_app_palette(app, self._theme, self._selected_accent)
        self._set_mode(str(cfg.get("control_mode") or "api"), persist=False)
        self._apply_styles()

    def save_to_config(self) -> None:
        self._coord.bridge.handle_command(
            {
                "cmd": "save_config",
                "config": {
                    "control_mode": self._mode,
                    "provider": self._current_provider,
                    "base_url": self.inp_base_url.text().strip(),
                    "api_key": self.inp_api_key.text().strip(),
                    "model": self.inp_model.text().strip(),
                    "cursor_accent": self._selected_accent,
                    "restore_cursor": self._restore_val,
                    "ui_theme": self._theme,
                    "ui_font_scale": self._font_scale,
                    "ui_scale": self._ui_scale,
                    "batch_delay_ms": self._batch_delay_ms,
                    "glide_ms": self._glide_ms,
                },
            }
        )
        self.refresh_mcp_status()

    def apply_theme_and_scale(self) -> None:
        self._apply_styles()
        self.refresh_mcp_status()

    def _apply_styles(self) -> None:
        t = THEME_PALETTES.get(self._theme, THEME_PALETTES["blue"])
        accent = self._selected_accent
        fs_base = max(10, round(12 * self._font_scale))
        fs_title = max(14, round(18 * self._font_scale))
        fs_small = max(9, round(11 * self._font_scale))
        us = self._ui_scale

        self.lbl_font_val.setText(f"{round(self._font_scale * 100)}%")
        self.lbl_ui_val.setText(f"{round(self._ui_scale * 100)}%")
        self.lbl_batch_val.setText(f"{self._batch_delay_ms} ms")
        self.lbl_glide_val.setText(f"{self._glide_ms} ms")

        btn_h_sm = max(22, round(26 * us))
        btn_h_md = max(26, round(30 * us))
        btn_h_lg = max(30, round(36 * us))
        sw_sz = max(16, round(20 * us))
        pad_v = max(3, round(5 * us))
        pad_h = max(6, round(9 * us))

        self.btn_mode_api.setFixedHeight(btn_h_lg)
        self.btn_mode_mcp.setFixedHeight(btn_h_lg)
        self.btn_toggle_key.setFixedSize(max(52, round(64 * us)), btn_h_md)
        self.btn_check_models.setFixedHeight(btn_h_sm)
        self.btn_run_prompt.setFixedSize(max(58, round(72 * us)), btn_h_md)
        self.btn_copy_cfg.setFixedHeight(btn_h_md)
        self.btn_copy_prompt.setFixedHeight(btn_h_md)
        self.btn_restore.setFixedHeight(btn_h_sm)
        self.btn_hide.setFixedHeight(btn_h_lg)
        self.btn_save.setFixedHeight(btn_h_lg)
        for b in (self.btn_font_dec, self.btn_font_inc, self.btn_ui_dec, self.btn_ui_inc, self.btn_batch_dec, self.btn_batch_inc, self.btn_glide_dec, self.btn_glide_inc):
            b.setFixedSize(btn_h_sm, btn_h_sm)
        self.btn_batch_zero.setFixedHeight(btn_h_sm)
        self.btn_glide_zero.setFixedHeight(btn_h_sm)
        self.lbl_font_val.setMinimumWidth(max(40, round(46 * us)))
        self.lbl_ui_val.setMinimumWidth(max(40, round(46 * us)))
        self.lbl_batch_val.setMinimumWidth(max(52, round(60 * us)))
        self.lbl_glide_val.setMinimumWidth(max(52, round(60 * us)))

        self.setStyleSheet(
            f"QWidget {{ background: {t['window']}; color: {t['text']}; font-size: {fs_base}px; }}"
            f"#scrollBody {{ background: {t['window']}; }}"
            f"#panelCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 12px; }}"
            f"QLineEdit {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['input_border']}; border-radius: 8px; padding: {pad_v}px {pad_h}px; font-size: {fs_base}px; }}"
            f"QLineEdit:focus {{ border: 1.5px solid {accent}; }}"
            f"QListWidget {{ background: {t['surface']}; color: {t['code']}; border: 1px solid {t['input_border']}; border-radius: 8px; padding: 4px; font-size: {fs_base}px; }}"
            "QListWidget::item { padding: 4px 6px; border-radius: 4px; }"
            f"QListWidget::item:selected, QListWidget::item:hover {{ background: {t['btn_bg']}; color: {t['text']}; }}"
            f"QPushButton {{ background: {t['btn_bg']}; color: {t['text']}; border: 1px solid {t['input_border']}; border-radius: 8px; padding: 4px {pad_h}px; font-weight: 600; font-size: {fs_base}px; }}"
            f"QPushButton:hover {{ background: {t['btn_hover']}; }}"
            f"#btnPrimary {{ background: {accent}; color: {t['primary_text']}; border: none; font-weight: 700; }}"
        )

        self.lbl_title.setStyleSheet(f"font-size: {fs_title}px; font-weight: 700; color: {t['text']}; background: transparent;")
        self.lbl_sub.setStyleSheet(f"font-size: {fs_small}px; color: {t['muted']}; background: transparent;")
        for lb in self._section_lbls:
            lb.setStyleSheet(f"color: {t['muted']}; font-size: {fs_small}px; font-weight: 600; background: transparent;")

        m_col = t["ok_text"] if self._models_state == "ok" else (t["err_text"] if self._models_state == "err" else t["muted"])
        self.lbl_models_info.setStyleSheet(f"color: {m_col}; font-size: {fs_small}px; background: transparent;")
        hint_style = (
            f"background: {t['surface']}; color: {t['muted']}; border: 1px solid {t['border']}; "
            f"border-radius: 8px; padding: 6px 8px; font-size: {fs_small}px;"
        )
        self.lbl_batch_hint.setStyleSheet(hint_style)
        self.lbl_glide_hint.setStyleSheet(hint_style)

        self.lbl_cfg.setStyleSheet(
            f"background: {t['surface']}; color: {t['code']}; border: 1px solid {t['border']}; "
            f"border-radius: 8px; padding: 8px 10px; font-family: monospace; font-size: {fs_small}px;"
        )
        self.lbl_prompt_box.setStyleSheet(
            f"background: {t['surface']}; color: {t['code']}; border: 1px solid {t['border']}; "
            f"border-radius: 8px; padding: 8px 10px; font-size: {fs_small}px;"
        )

        active_tab = f"background: {accent}; color: {t['primary_text']}; border: none; font-weight: 700; border-radius: 8px; font-size: {fs_base}px;"
        idle_tab = f"background: {t['btn_bg']}; color: {t['text']}; border: 1px solid {t['input_border']}; font-weight: 600; border-radius: 8px; font-size: {fs_base}px;"
        self.btn_mode_api.setStyleSheet(active_tab if self._mode == "api" else idle_tab)
        self.btn_mode_mcp.setStyleSheet(active_tab if self._mode == "mcp" else idle_tab)

        for p, btn in self._prov_btns.items():
            btn.setFixedHeight(btn_h_sm)
            btn.setStyleSheet(active_tab if p == self._current_provider else idle_tab)

        for tid, tb in self._theme_btns.items():
            tb.setFixedHeight(btn_h_sm)
            tb.setStyleSheet(active_tab if tid == self._theme else idle_tab)

        for col_hex, sb in self._swatch_btns.items():
            sb.setFixedSize(sw_sz, sw_sz)
            border = f"2px solid {t['text']}" if self._selected_accent == col_hex else f"1px solid {t['input_border']}"
            sb.setStyleSheet(f"background: {col_hex}; border: {border}; border-radius: {sw_sz // 2}px; padding: 0;")
