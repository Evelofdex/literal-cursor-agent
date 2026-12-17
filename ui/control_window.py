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
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from agent import config as agent_config


def apply_dark_fusion_palette(app: QApplication) -> None:
    """Force dark Fusion palette so Qt6/Wayland popups, menus, and scrollbars never render white."""
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#0b101d"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#f8fafc"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#0f172a"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#111827"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#0f172a"))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#f8fafc"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#f8fafc"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#1e293b"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#e2e8f0"))
    pal.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#38bdf8"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#090d16"))
    app.setPalette(pal)


class ControlWindow(QWidget):
    """Standalone dark-mode Control Center with API Key vs MCP mode switcher."""

    PROVIDERS = ("9router", "openrouter", "openai", "ollama", "gemini")
    ACCENTS = ("#38bdf8", "#34d399", "#a78bfa", "#f59e0b", "#fb7185", "#e2e8f0")

    def __init__(self, coordinator: Any) -> None:
        super().__init__()
        self._coord = coordinator
        self._draft_keys: dict[str, str] = {}
        self._current_provider = "9router"
        self._selected_accent = "#38bdf8"
        self._restore_val = True
        self._show_key = False
        self._mode = "api"
        self._last_mcp_state: tuple[Any, ...] | None = None

        self.setWindowTitle("Kursor AI Agent — Control Center")
        self.setMinimumSize(520, 560)
        self.resize(560, 620)

        self._build_ui()
        self._apply_styles()
        self.load_from_config()

        self._mcp_timer = QTimer(self)
        self._mcp_timer.setInterval(1500)
        self._mcp_timer.timeout.connect(self.refresh_mcp_status)
        self._mcp_timer.start()
        self.refresh_mcp_status()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # Header
        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        lbl_title = QLabel("Kursor AI Agent", self)
        lbl_title.setStyleSheet("font-size: 18px; font-weight: 700; color: #f8fafc;")
        lbl_sub = QLabel("Choose how the desktop agent is powered", self)
        lbl_sub.setStyleSheet("font-size: 11px; color: #94a3b8;")
        title_col.addWidget(lbl_title)
        title_col.addWidget(lbl_sub)
        hdr.addLayout(title_col, 1)

        self.lbl_header_badge = QLabel("API Mode", self)
        self.lbl_header_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hdr.addWidget(self.lbl_header_badge)
        root.addLayout(hdr)

        # Segmented Mode Switcher (API Key vs MCP)
        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        self.btn_mode_api = QPushButton("API Key / Provider", self)
        self.btn_mode_api.setFixedHeight(36)
        self.btn_mode_api.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_api.clicked.connect(lambda: self._set_mode("api"))

        self.btn_mode_mcp = QPushButton("MCP (External Agent)", self)
        self.btn_mode_mcp.setFixedHeight(36)
        self.btn_mode_mcp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_mcp.clicked.connect(lambda: self._set_mode("mcp"))

        mode_row.addWidget(self.btn_mode_api, 1)
        mode_row.addWidget(self.btn_mode_mcp, 1)
        root.addLayout(mode_row)

        # Stacked Content
        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        # ---- Page 0: API Key / Provider ----
        api_page = QFrame(self)
        api_page.setObjectName("panelCard")
        api_lay = QVBoxLayout(api_page)
        api_lay.setContentsMargins(14, 14, 14, 14)
        api_lay.setSpacing(10)

        api_lay.addWidget(self._section_lbl("Provider"))
        prov_row = QHBoxLayout()
        prov_row.setSpacing(6)
        self._prov_btns: dict[str, QPushButton] = {}
        for p in self.PROVIDERS:
            btn = QPushButton(p, api_page)
            btn.setFixedHeight(28)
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
        self.btn_toggle_key.setFixedSize(64, 30)
        self.btn_toggle_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_key.clicked.connect(self._toggle_key_vis)
        key_row.addWidget(self.btn_toggle_key)
        api_lay.addLayout(key_row)

        mod_hdr = QHBoxLayout()
        mod_hdr.addWidget(self._section_lbl("Model (leave blank = auto)"), 1)
        btn_check_models = QPushButton("Check Models", api_page)
        btn_check_models.setFixedHeight(24)
        btn_check_models.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_check_models.clicked.connect(self._check_models)
        mod_hdr.addWidget(btn_check_models)
        api_lay.addLayout(mod_hdr)

        self.inp_model = QLineEdit(api_page)
        self.inp_model.setPlaceholderText("Auto (or type / pick from list below)")
        api_lay.addWidget(self.inp_model)

        self.lbl_models_info = QLabel("Click 'Check Models' to test connection and list models.", api_page)
        self.lbl_models_info.setWordWrap(True)
        self.lbl_models_info.setStyleSheet("color: #94a3b8; font-size: 11px;")
        api_lay.addWidget(self.lbl_models_info)

        self.lst_models = QListWidget(api_page)
        self.lst_models.setMaximumHeight(96)
        self.lst_models.hide()
        self.lst_models.itemClicked.connect(lambda item: self.inp_model.setText(item.text()))
        api_lay.addWidget(self.lst_models)

        api_lay.addStretch(1)

        # Quick run prompt bar
        run_row = QHBoxLayout()
        run_row.setSpacing(6)
        self.inp_prompt = QLineEdit(api_page)
        self.inp_prompt.setPlaceholderText("Run a task directly with the AI cursor...")
        self.inp_prompt.returnPressed.connect(self._run_prompt)
        run_row.addWidget(self.inp_prompt, 1)
        self.btn_run_prompt = QPushButton("Run", api_page)
        self.btn_run_prompt.setObjectName("btnPrimary")
        self.btn_run_prompt.setFixedSize(72, 30)
        self.btn_run_prompt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run_prompt.clicked.connect(self._run_prompt)
        run_row.addWidget(self.btn_run_prompt)
        api_lay.addLayout(run_row)

        self.stack.addWidget(api_page)

        # ---- Page 1: MCP (External Agent) ----
        mcp_page = QFrame(self)
        mcp_page.setObjectName("panelCard")
        mcp_lay = QVBoxLayout(mcp_page)
        mcp_lay.setContentsMargins(14, 14, 14, 14)
        mcp_lay.setSpacing(10)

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
        lbl_cfg = QLabel(self._mcp_config_snippet, mcp_page)
        lbl_cfg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lbl_cfg.setStyleSheet(
            "background: #090d16; color: #e2e8f0; border: 1px solid #1e293b; "
            "border-radius: 8px; padding: 8px 10px; font-family: monospace; font-size: 11px;"
        )
        mcp_lay.addWidget(lbl_cfg)

        self.btn_copy_cfg = QPushButton("Copy MCP Config", mcp_page)
        self.btn_copy_cfg.setFixedHeight(30)
        self.btn_copy_cfg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_cfg.clicked.connect(self._copy_mcp_config)
        mcp_lay.addWidget(self.btn_copy_cfg)

        mcp_lay.addWidget(self._section_lbl("2. Tell any AI agent (Antigravity, Claude, Cursor, etc.):"))
        lbl_prompt = QLabel(f'"{self._mcp_prompt_snippet}"', mcp_page)
        lbl_prompt.setWordWrap(True)
        lbl_prompt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lbl_prompt.setStyleSheet(
            "background: #090d16; color: #cbd5e1; border: 1px solid #1e293b; "
            "border-radius: 8px; padding: 8px 10px; font-size: 11px;"
        )
        mcp_lay.addWidget(lbl_prompt)

        self.btn_copy_prompt = QPushButton("Copy Agent Prompt", mcp_page)
        self.btn_copy_prompt.setFixedHeight(30)
        self.btn_copy_prompt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_prompt.clicked.connect(self._copy_mcp_prompt)
        mcp_lay.addWidget(self.btn_copy_prompt)

        mcp_lay.addStretch(1)
        self.stack.addWidget(mcp_page)

        # Cursor preferences bar
        pref_card = QFrame(self)
        pref_card.setObjectName("panelCard")
        pref_lay = QHBoxLayout(pref_card)
        pref_lay.setContentsMargins(12, 10, 12, 10)
        pref_lay.setSpacing(8)

        pref_lay.addWidget(self._section_lbl("Cursor:"))
        self._swatch_btns: dict[str, QPushButton] = {}
        for col_hex in self.ACCENTS:
            sb = QPushButton("", pref_card)
            sb.setFixedSize(20, 20)
            sb.setCursor(Qt.CursorShape.PointingHandCursor)
            sb.clicked.connect(lambda _=False, ch=col_hex: self._pick_accent(ch))
            pref_lay.addWidget(sb)
            self._swatch_btns[col_hex] = sb

        pref_lay.addStretch(1)
        self.btn_restore = QPushButton("Restore Mouse: ON", pref_card)
        self.btn_restore.setFixedHeight(28)
        self.btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_restore.clicked.connect(self._toggle_restore)
        pref_lay.addWidget(self.btn_restore)
        root.addWidget(pref_card)

        # Footer buttons
        footer = QHBoxLayout()
        footer.setSpacing(8)
        btn_hide = QPushButton("Hide to Tray", self)
        btn_hide.setFixedHeight(34)
        btn_hide.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_hide.clicked.connect(self.hide)
        footer.addWidget(btn_hide, 1)

        self.btn_save = QPushButton("Save & Apply", self)
        self.btn_save.setObjectName("btnPrimary")
        self.btn_save.setFixedHeight(34)
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.clicked.connect(self.save_to_config)
        footer.addWidget(self.btn_save, 2)
        root.addLayout(footer)

    def _section_lbl(self, text: str) -> QLabel:
        lb = QLabel(text, self)
        lb.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        return lb

    def _set_mode(self, mode: str) -> None:
        self._mode = "mcp" if mode == "mcp" else "api"
        self.stack.setCurrentIndex(1 if self._mode == "mcp" else 0)
        self._apply_styles()
        if self._mode == "mcp":
            self.refresh_mcp_status()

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
        self.lbl_models_info.setText("Click 'Check Models' to test connection and list models.")
        self.lbl_models_info.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self._apply_styles()

    def _toggle_key_vis(self) -> None:
        self._show_key = not self._show_key
        self.inp_api_key.setEchoMode(QLineEdit.EchoMode.Normal if self._show_key else QLineEdit.EchoMode.Password)
        self.btn_toggle_key.setText("Hide" if self._show_key else "Show")

    def _pick_accent(self, col_hex: str) -> None:
        self._selected_accent = col_hex
        self._apply_styles()

    def _toggle_restore(self) -> None:
        self._restore_val = not self._restore_val
        self.btn_restore.setText(f"Restore Mouse: {'ON' if self._restore_val else 'OFF'}")

    def _check_models(self) -> None:
        self.lbl_models_info.setText("Checking models...")
        self.lbl_models_info.setStyleSheet("color: #94a3b8; font-size: 11px;")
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
            self.lbl_models_info.setText(f"{len(models)} models available at {ev.get('base_url', '')}")
            self.lbl_models_info.setStyleSheet("color: #34d399; font-size: 11px;")
        else:
            self.lst_models.hide()
            self.lbl_models_info.setText(f"Offline: {ev.get('error', '')}")
            self.lbl_models_info.setStyleSheet("color: #f87171; font-size: 11px;")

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

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if hasattr(self, "_mcp_timer") and not self._mcp_timer.isActive():
            self._mcp_timer.start()
        self.refresh_mcp_status()

    def hideEvent(self, event) -> None:
        if hasattr(self, "_mcp_timer") and self._mcp_timer.isActive():
            self._mcp_timer.stop()
        super().hideEvent(event)

    def refresh_mcp_status(self) -> None:
        st = agent_config.read_mcp_status()
        clients = list(st.get("clients") or [])
        count = int(st.get("count") or len(clients))
        connected = bool(st.get("connected") and count > 0)
        client_sig = tuple(
            (c.get("client") or "MCP Client", c.get("pid"), c.get("last_tool") or "")
            for c in clients
        )
        state_key = (connected, count, client_sig, self._mode, self._current_provider)
        if state_key == self._last_mcp_state:
            return
        self._last_mcp_state = state_key
        if connected:
            lines = [f"● {count} MCP Agent{'s' if count != 1 else ''} Connected:"]
            for c in clients:
                cname = c.get("client") or "MCP Client"
                cpid = c.get("pid")
                ctool = c.get("last_tool")
                extra = f" • {ctool}" if ctool else ""
                lines.append(f"  • {cname} (pid {cpid}{extra})")
            self.lbl_mcp_status.setText("\n".join(lines))
            self.lbl_mcp_status.setStyleSheet(
                "background: rgba(6,78,59,170); color: #34d399; border: 1px solid #10b981; "
                "border-radius: 8px; padding: 8px 10px; font-size: 12px; font-weight: 600;"
            )
            if self._mode == "mcp":
                self.lbl_header_badge.setText(f"● MCP ({count})")
                self.lbl_header_badge.setStyleSheet(
                    "background: rgba(6,78,59,170); color: #34d399; border: 1px solid #10b981; "
                    "border-radius: 10px; padding: 4px 10px; font-size: 11px; font-weight: 700;"
                )
        else:
            self.lbl_mcp_status.setText("○ 0 MCP Agents Connected (waiting...)")
            self.lbl_mcp_status.setStyleSheet(
                "background: #0f172a; color: #cbd5e1; border: 1px solid #334155; "
                "border-radius: 8px; padding: 8px 10px; font-size: 12px; font-weight: 600;"
            )
            if self._mode == "mcp":
                self.lbl_header_badge.setText("○ MCP (0)")
                self.lbl_header_badge.setStyleSheet(
                    "background: #1e293b; color: #cbd5e1; border: 1px solid #334155; "
                    "border-radius: 10px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
                )
        if self._mode == "api":
            self.lbl_header_badge.setText(f"API • {self._current_provider}")
            self.lbl_header_badge.setStyleSheet(
                "background: #1e293b; color: #38bdf8; border: 1px solid #334155; "
                "border-radius: 10px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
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
        self._set_mode(str(cfg.get("control_mode") or "api"))

    def save_to_config(self) -> None:
        self._coord.last_error = ""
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
                },
            }
        )
        self.refresh_mcp_status()

    def _apply_styles(self) -> None:
        accent = self._selected_accent
        self.setStyleSheet(
            "QWidget { background: #0b101d; color: #f8fafc; font-size: 12px; }"
            "#panelCard { background: #111827; border: 1px solid #1e293b; border-radius: 12px; }"
            "QLineEdit { background: #090d16; color: #f8fafc; border: 1px solid #334155; border-radius: 8px; padding: 5px 9px; }"
            f"QLineEdit:focus {{ border: 1.5px solid {accent}; }}"
            "QListWidget { background: #090d16; color: #e2e8f0; border: 1px solid #334155; border-radius: 8px; padding: 4px; }"
            "QListWidget::item { padding: 4px 6px; border-radius: 4px; }"
            "QListWidget::item:selected, QListWidget::item:hover { background: #1e293b; color: #ffffff; }"
            "QPushButton { background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 8px; padding: 4px 10px; font-weight: 600; }"
            "QPushButton:hover { background: #334155; }"
            f"#btnPrimary {{ background: {accent}; color: #090d16; border: none; font-weight: 700; }}"
        )

        active_tab = f"background: {accent}; color: #090d16; border: none; font-weight: 700; border-radius: 8px;"
        idle_tab = "background: #1e293b; color: #cbd5e1; border: 1px solid #334155; font-weight: 600; border-radius: 8px;"
        self.btn_mode_api.setStyleSheet(active_tab if self._mode == "api" else idle_tab)
        self.btn_mode_mcp.setStyleSheet(active_tab if self._mode == "mcp" else idle_tab)

        for p, btn in self._prov_btns.items():
            btn.setStyleSheet(active_tab if p == self._current_provider else idle_tab)

        for col_hex, sb in self._swatch_btns.items():
            border = "2px solid #ffffff" if self._selected_accent == col_hex else "1px solid #334155"
            sb.setStyleSheet(f"background: {col_hex}; border: {border}; border-radius: 10px; padding: 0;")
