# -*- coding: utf-8 -*-
"""
QuickAsk 主入口：Windows 原生全局热键 + 系统托盘 + 划词/框选调度。
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
if os.name == "nt":
    from ctypes import wintypes
from pathlib import Path
import sqlite3
import sys
import time
import threading
from typing import Any, Callable, Dict, Optional, Tuple

from PyQt6.QtCore import QAbstractNativeEventFilter, QObject, QPoint, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QFont, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from ui_corners import smooth_rect

BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
from platform_utils import resolve_default_config_path  # noqa: E402
DEFAULT_CONFIG_PATH = resolve_default_config_path(BASE_DIR)
REQUIRED_KEYS = ("hotkeys", "capture", "ui")
SINGLE_INSTANCE_KEY = "QuickAsk_SingleInstance_v1"
MAX_MEMORY_CHARS = 8000

HOTKEY_ID_SMART = 1001
HOTKEY_ID_REGION = 1002
HOTKEY_ID_TOGGLE = 1003
HOTKEY_ID_PROBE = 1099
DEFAULT_HOTKEY_SMART = "Alt+Q"
DEFAULT_HOTKEY_REGION = "Alt+Shift+Q"
DEFAULT_HOTKEY_TOGGLE = "Ctrl+Alt+Q"
HOTKEY_NAMES = {HOTKEY_ID_SMART: "smart_ask", HOTKEY_ID_REGION: "region_capture", HOTKEY_ID_TOGGLE: "toggle_popup"}
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000


def save_config_atomic(config_path: Path, cfg: Dict[str, Any]) -> None:
    """使用同目录临时文件 + fsync + os.replace 原子写入配置，防止写盘中断损坏 config.json。"""
    target = Path(config_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".{target.name}.tmp.{os.getpid()}"
    content = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
    try:
        with tmp_path.open("w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(str(tmp_path), str(target))
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def build_default_config(lang: Optional[str] = None) -> Dict[str, Any]:
    """生成一份干净、无私有路径与硬编码代理的通用默认配置，默认自动跟随系统语言。"""
    from i18n import detect_system_lang

    resolved_lang = lang if lang in ("zh", "en") else detect_system_lang()
    return {
        "default_model": "",
        "providers": {},
        "models": [],
        "hotkeys": {
            "smart_ask": DEFAULT_HOTKEY_SMART,
            "region_capture": DEFAULT_HOTKEY_REGION,
            "toggle_popup": DEFAULT_HOTKEY_TOGGLE,
        },
        "capture": {
            "screenshot_dir": "~/Pictures/QuickAsk",
            "clipboard_wait_ms": 130,
            "retention_days": 7,
        },
        "context": {
            "history_turns": 6,
            "max_tokens": 0,
            "memory_enabled": False,
        },
        "agent": {
            "enabled": False,
            "workspace_dir": "",
            "recent_workspaces": [],
        },
        "ui": {
            "theme": "dark",
            "lang": resolved_lang,
            "pinned": False,
            "instant": False,
            "width_ratio": 0.5,
            "height_ratio": 0.5,
        },
    }


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(f"配置文件不存在: {config_path}")
    with config_path.open("r", encoding="utf-8") as f:
        cfg = json.load(f)
    if not isinstance(cfg, dict):
        raise ValueError("配置文件根节点必须是 JSON 对象")
    for key in REQUIRED_KEYS:
        if key not in cfg:
            raise ValueError(f"配置文件缺少必需字段: {key}")

    def _require_dict_section(name: str) -> Dict[str, Any]:
        val = cfg.get(name)
        if val is None:
            if name in cfg:
                raise ValueError(f"配置节 {name} 类型损坏（期望对象，实际为 null）")
            cfg[name] = {}
            return cfg[name]
        if not isinstance(val, dict):
            raise ValueError(f"配置节 {name} 类型损坏（期望对象，实际为 {type(val).__name__}）")
        return val

    if "models" in cfg and not isinstance(cfg["models"], list):
        raise ValueError("配置字段 models 必须是数组")
    if "providers" in cfg and not isinstance(cfg["providers"], dict):
        raise ValueError("配置字段 providers 必须是对象")

    hk = _require_dict_section("hotkeys")
    hk.setdefault("smart_ask", DEFAULT_HOTKEY_SMART)
    hk.setdefault("region_capture", DEFAULT_HOTKEY_REGION)
    hk.setdefault("toggle_popup", DEFAULT_HOTKEY_TOGGLE)
    if any(not isinstance(hk[name], str) for name in HOTKEY_NAMES.values()):
        raise ValueError("配置节 hotkeys 中的快捷键必须是字符串")

    if "video" in cfg:
        options = _require_dict_section("video")
        for key, lo, hi in (("video_seconds", 1, 120), ("video_opacity", 20, 100)):
            if key in options and (type(options[key]) is not int or not lo <= options[key] <= hi):
                options.pop(key)
        for key in ("video_back", "video_forward", "video_next", "video_pass", "video_toggle"):
            if key in options:
                try:
                    options[key] = normalize_hotkey_spec(str(options[key]), video=True)
                except ValueError:
                    options.pop(key)

    cap = _require_dict_section("capture")
    if not str(cap.get("screenshot_dir") or "").strip():
        cap["screenshot_dir"] = "~/Pictures/QuickAsk"
    cap.setdefault("clipboard_wait_ms", 130)
    cap.setdefault("retention_days", 7)
    try:
        cap["clipboard_wait_ms"] = max(40, min(2000, int(cap["clipboard_wait_ms"])))
        cap["retention_days"] = max(0, min(365, int(cap["retention_days"])))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"配置节 capture 数值字段无效: {exc}") from exc

    ctx = _require_dict_section("context")
    ctx.setdefault("history_turns", 6)
    ctx.setdefault("max_tokens", 0)
    ctx.setdefault("memory_enabled", False)
    try:
        ctx["history_turns"] = max(0, min(30, int(ctx["history_turns"])))
        ctx["max_tokens"] = max(0, min(128000, int(ctx["max_tokens"])))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"配置节 context 数值字段无效: {exc}") from exc

    agent = _require_dict_section("agent")
    agent.setdefault("enabled", False)
    agent.setdefault("workspace_dir", "")
    agent.setdefault("recent_workspaces", [])
    if not isinstance(agent["recent_workspaces"], list):
        agent["recent_workspaces"] = []

    ui = _require_dict_section("ui")
    ui.setdefault("theme", "dark")
    ui.setdefault("pinned", False)
    ui.setdefault("instant", False)
    ui.setdefault("width_ratio", 0.5)
    ui.setdefault("height_ratio", 0.5)
    try:
        wr = float(ui["width_ratio"])
        hr = float(ui["height_ratio"])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"配置节 ui 窗口比例无效: {exc}") from exc
    if not (0.1 <= wr <= 1.0 and 0.1 <= hr <= 1.0):
        raise ValueError(f"配置节 ui 窗口比例超出有效范围 [0.1, 1.0]: width_ratio={wr}, height_ratio={hr}")
    ui["width_ratio"] = wr
    ui["height_ratio"] = hr
    return cfg


def load_or_recover_config(
    config_path: Path = DEFAULT_CONFIG_PATH,
    *,
    interactive: bool = False,
    legacy_candidates: Optional[list[Path]] = None,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    安全加载配置：
    - 首次缺少 config.json 时，若提供旧版候选路径则先尝试无感迁移，否则自动生成通用默认配置，绝不闪退；
    - JSON 语法损坏或缺必需字段时，交互模式弹窗让用户选择「备份并重置」或「退出手动修复」，
      非交互模式自动备份为 .broken 并以默认配置降级启动。
    返回 (cfg_or_None, startup_notice)。
    """
    from i18n import detect_system_lang, t
    from platform_utils import migrate_legacy_config_if_needed

    sys_lang = detect_system_lang()
    target = Path(config_path).resolve()
    if not target.exists():
        if legacy_candidates:
            migrated_from = migrate_legacy_config_if_needed(target, legacy_candidates)
            if migrated_from is not None:
                try:
                    return load_config(target), t("cfg_migrated_notice", sys_lang)
                except (json.JSONDecodeError, ValueError, TypeError, AttributeError, OSError):
                    pass
        cfg = build_default_config(lang=sys_lang)
        try:
            save_config_atomic(target, cfg)
            return cfg, t("cfg_created_notice", sys_lang)
        except OSError as exc:
            return cfg, t("cfg_readonly_notice", sys_lang, err=exc)

    try:
        return load_config(target), ""
    except (json.JSONDecodeError, ValueError, TypeError, AttributeError, OSError) as exc:
        if interactive:
            box = QMessageBox()
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(t("cfg_broken_title", sys_lang))
            box.setText(t("cfg_broken_text", sys_lang, path=target, err=exc))
            btn_reset = box.addButton(t("cfg_broken_btn_reset", sys_lang), QMessageBox.ButtonRole.AcceptRole)
            btn_open = box.addButton(t("cfg_broken_btn_open", sys_lang), QMessageBox.ButtonRole.ActionRole)
            box.addButton(t("cfg_broken_btn_exit", sys_lang), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_open:
                if os.name == "nt":
                    try:
                        os.startfile(str(target))
                    except OSError:
                        pass
                return None, ""
            if clicked is not btn_reset:
                return None, ""

        backup_path = target.with_name(f"{target.name}.broken")
        try:
            if backup_path.exists():
                backup_path = target.with_name(f"{target.name}.broken.{time.time_ns()}")
            with target.open("rb") as source, backup_path.open("xb") as backup:
                backup.write(source.read())
                backup.flush()
                os.fsync(backup.fileno())
            cfg = build_default_config(lang=sys_lang)
            save_config_atomic(target, cfg)
        except OSError as exc:
            msg = (f"Backup or reset failed. Original configuration retained. {exc}" if sys_lang == "en"
                   else f"备份或重置失败，原配置已保留。{exc}")
            if interactive:
                QMessageBox.critical(None, t("cfg_broken_title", sys_lang), msg)
            return None, msg
        return cfg, t("cfg_broken_recovered", sys_lang, backup=backup_path.name)


def normalize_hotkey_spec(spec: str, *, video=False) -> str:
    """校验并标准化热键字符串（如 'shift+alt+a' -> 'Alt+Shift+A'），F1–F12 可单独使用。"""
    mods, vk = parse_hotkey(spec)
    mod_only = mods & ~MOD_NOREPEAT
    if mod_only == 0 and not (0x70 <= vk <= 0x7B):
        raise ValueError("字母和数字快捷键必须包含至少一个修饰键（Ctrl / Alt / Shift / Win）")
    parts: list[str] = []
    if mod_only & MOD_CONTROL:
        parts.append("Ctrl")
    if mod_only & MOD_ALT:
        parts.append("Alt")
    if mod_only & MOD_SHIFT:
        parts.append("Shift")
    if mod_only & MOD_WIN:
        parts.append("Win")
    if 0x70 <= vk <= 0x7B:
        parts.append(f"F{vk - 0x70 + 1}")
    else:
        parts.append(chr(vk))
    return "+".join(parts)


def probe_hotkey_available(
    spec: str,
    already_owned: Optional[set[Tuple[int, int]]] = None,
    *, video=False,
) -> Tuple[bool, str, str]:
    """
    校验热键语法并做 Windows 系统级占用预检。
    返回 (ok, normalized_spec, error_message)。
    """
    try:
        normalized = normalize_hotkey_spec(spec, video=video)
        mods, vk = parse_hotkey(normalized)
    except ValueError as exc:
        return False, "", str(exc)

    if already_owned and (mods, vk) in already_owned:
        return True, normalized, ""

    if os.name != "nt":
        return True, normalized, ""

    user32 = ctypes.windll.user32
    if user32.RegisterHotKey(None, HOTKEY_ID_PROBE, mods, vk):
        user32.UnregisterHotKey(None, HOTKEY_ID_PROBE)
        return True, normalized, ""
    return False, normalized, f"全局快捷键 {normalized} 已被其他软件占用，请换一个组合"


def parse_hotkey(spec: str) -> Tuple[int, int]:
    """将 'Alt+Q'、'Alt+Shift+Q' 等热键字符串解析为 Win32 (modifiers, vk_code)。"""
    tokens = [t.strip().upper() for t in spec.split("+") if t.strip()]
    if not tokens:
        raise ValueError(f"无效热键定义: {spec}")
    mods = MOD_NOREPEAT
    vk = 0
    for tok in tokens:
        if tok in ("ALT", "OPTION", "OPT"):
            mods |= MOD_ALT
        elif tok in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif tok == "SHIFT":
            mods |= MOD_SHIFT
        elif tok in ("WIN", "META", "CMD", "COMMAND", "SUPER"):
            mods |= MOD_WIN
        elif len(tok) == 1 and ("A" <= tok <= "Z" or "0" <= tok <= "9"):
            vk = ord(tok)
        elif tok.startswith("F") and tok[1:].isdigit():
            num = int(tok[1:])
            if 1 <= num <= 12:
                vk = 0x70 + (num - 1)
            else:
                raise ValueError(f"不支持的功能键: {tok}")
        else:
            raise ValueError(f"不支持的热键按键: {tok}")
    if vk == 0:
        raise ValueError(f"热键缺少主键: {spec}")
    return mods, vk


def build_tray_icon() -> QIcon:
    """优先加载高定冷玻璃应用图标（assets/quickask.ico / .png），缺失时安全回退矢量自绘。"""
    resource_root = Path(getattr(sys, "_MEIPASS", BASE_DIR))
    for candidate in (
        resource_root / "assets" / "quickask.ico",
        resource_root / "assets" / "quickask.png",
        BASE_DIR / "assets" / "quickask.ico",
        BASE_DIR / "assets" / "quickask.png",
    ):
        if candidate.exists():
            icon = QIcon(str(candidate))
            if not icon.isNull():
                return icon

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor("#38BDF8"), 3))
    p.setBrush(QColor("#111726"))
    p.drawPath(smooth_rect(QRectF(6, 6, 52, 52), 14))

    font = QFont("Segoe UI", 28)
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor("#EDF0F7"))
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "Q")
    p.end()
    return QIcon(pix)


def hotkey_spec_to_pynput(spec: str) -> str:
    """将标准热键字符串（如 'Alt+Shift+Q' / 'Cmd+F1'）转换为 pynput GlobalHotKeys 语法。"""
    mods, vk = parse_hotkey(spec)
    mod_only = mods & ~MOD_NOREPEAT
    if mod_only == 0 and not (0x70 <= vk <= 0x7B):
        raise ValueError("字母和数字快捷键必须包含至少一个修饰键")
    parts: list[str] = []
    if mod_only & MOD_CONTROL:
        parts.append("<ctrl>")
    if mod_only & MOD_ALT:
        parts.append("<alt>")
    if mod_only & MOD_SHIFT:
        parts.append("<shift>")
    if mod_only & MOD_WIN:
        parts.append("<cmd>")
    if 0x70 <= vk <= 0x7B:
        parts.append(f"<f{vk - 0x70 + 1}>")
    else:
        parts.append(chr(vk).lower())
    return "+".join(parts)


class _HotkeySignalBridge(QObject):
    """把后台监听线程（pynput）触发的热键安全投递回 Qt 主线程。"""

    triggered = pyqtSignal(int)


class PynputHotkeyManager:
    """macOS / Linux 跨平台全局热键管理器（基于 pynput.keyboard.GlobalHotKeys）。"""

    def __init__(self, on_hotkey: Callable[[int], None]) -> None:
        self._on_hotkey = on_hotkey
        self._listener: Any = None
        self._active_specs: Dict[int, str] = {}

    @property
    def active_specs(self) -> Dict[int, str]:
        return dict(self._active_specs)

    def start(self, mapping: Dict[int, str]) -> Tuple[bool, str]:
        self.stop()
        if not mapping:
            return True, ""
        try:
            from pynput import keyboard as _pynput_kb
        except Exception as exc:
            return False, f"pynput 不可用（{exc}）"

        hotkeys: Dict[str, Callable[[], None]] = {}
        valid_specs: Dict[int, str] = {}
        for hk_id, spec in mapping.items():
            pynput_combo = hotkey_spec_to_pynput(spec)
            hotkeys[pynput_combo] = (lambda _id=hk_id: self._on_hotkey(_id))
            valid_specs[hk_id] = normalize_hotkey_spec(spec)
        try:
            listener = _pynput_kb.GlobalHotKeys(hotkeys)
            listener.daemon = True
            listener.start()
            self._listener = listener
            self._active_specs = valid_specs
            return True, ""
        except Exception as exc:
            self._listener = None
            self._active_specs.clear()
            return False, str(exc)

    def stop(self) -> None:
        listener = self._listener
        self._listener = None
        self._active_specs.clear()
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass


class Win32HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey) -> None:
        super().__init__()
        self._on_hotkey = on_hotkey

    def nativeEventFilter(self, event_type, message):
        if os.name == "nt" and event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self._on_hotkey(int(msg.wParam))
                return True, 0
        return False, 0


class QuickAskApp:
    _exiting = False

    def __init__(
        self,
        cfg: Dict[str, Any],
        qt_app: QApplication,
        config_path: Path = DEFAULT_CONFIG_PATH,
        ipc_server: Optional[QLocalServer] = None,
    ) -> None:
        from agent_tools import UndoManager
        from capture import RegionCaptureOverlay
        from history_store import HistoryStore
        from i18n import resolve_lang
        from ui_popup import QuickAskPopup

        self.cfg = cfg
        self.qt_app = qt_app
        self.config_path = Path(config_path).resolve()
        self.history_store = HistoryStore(self.config_path.parent / "history.db")
        self.undo_manager = UndoManager()
        self.ipc_server = ipc_server
        self._lang = resolve_lang(cfg)
        self._last_source_label = "桌面"
        self._registered_ids: list[int] = []
        self._registered_combos: Dict[int, Tuple[int, int]] = {}
        self._paused_hotkey_combos: Optional[Dict[int, Tuple[int, int]]] = None
        self._hotkey_conflicts: list[str] = []
        self._active_request_id: int = 0
        self._worker = None
        self._compact_session_id = ""
        self._retiring_workers: list[Any] = []
        self._capturing_smart: bool = False
        self._capture_return_to_popup: bool = False
        self._capture_append_mode: bool = False
        self._capture_return_to_board: bool = False
        self._capture_hidden_pins: list[Any] = []
        self._last_tray_toggle_at: float = 0.0
        self._pin_manager = None
        self._refboard = None
        self._hk_filter = None
        self._pynput_hk_bridge: Optional[_HotkeySignalBridge] = None
        self._pynput_hk_manager: Optional[PynputHotkeyManager] = None
        self._paused_posix_specs: Optional[Dict[int, str]] = None

        raw_shot_dir = str((cfg.get("capture") or {}).get("screenshot_dir") or "~/Pictures/QuickAsk")
        self.screenshot_dir = Path(raw_shot_dir).expanduser()
        self.popup = QuickAskPopup(cfg, config_path=self.config_path)
        self.popup.usage_summary = self.history_store.usage_summary
        self.overlay = RegionCaptureOverlay(self.screenshot_dir, lang=self._lang)
        self.popup.hide_blocked = lambda: bool(
            self._worker is not None or self._capturing_smart or self.overlay.isVisible()
        )

        self.overlay.captured_action.connect(self._on_region_action_captured)
        self.overlay.copied.connect(self._on_region_copied)
        self.overlay.cancelled.connect(self._on_region_cancelled)
        self.overlay.capture_warning.connect(self.popup.set_status)
        self.popup.recapture_requested.connect(self.trigger_region_capture)
        self.popup.send_requested.connect(self._on_send_requested)
        self.popup.compact_requested.connect(self._on_compact_requested)
        self.popup.stop_requested.connect(self._stop_worker)
        self.popup.handoff_requested.connect(self._on_handoff_requested)
        self.popup.open_config_requested.connect(self._open_config_file)
        self.popup.open_config_dir_requested.connect(self._open_config_dir)
        self.popup.open_memory_requested.connect(self._open_memory_file)
        self.popup.save_settings_requested.connect(self._on_save_settings)
        self.popup.quick_add_provider_requested.connect(self._on_quick_add_provider)
        self.popup.apply_scanned_models_requested.connect(self._on_apply_scanned_models)
        self._plan_cancel = None
        self.popup.chatgpt_plan_requested.connect(self._on_chatgpt_plan)
        self.popup.remove_model_requested.connect(self._on_remove_model)
        self.popup.default_model_changed.connect(self._on_default_model_changed)
        self.popup.save_session_requested.connect(self._on_save_session)
        self.popup.list_sessions_requested.connect(self._on_list_sessions)
        self.popup.load_session_requested.connect(self._on_load_session)
        self.popup.delete_session_requested.connect(self._on_delete_session)
        self.popup.clear_sessions_requested.connect(self._on_clear_sessions)
        self.popup.theme_changed.connect(self._on_theme_changed)
        self.popup.pin_changed.connect(self._on_pin_changed)
        self.popup.hotkey_recording_changed.connect(self._on_hotkey_recording_changed)
        self.popup.auto_start_changed.connect(self._on_auto_start_changed)
        self.popup.ocean_counts_changed.connect(self._on_ocean_counts_changed)
        self.popup.bg_scene_changed.connect(self._on_bg_scene_changed)
        self.popup.agent_mode_changed.connect(self._on_agent_mode_changed)
        self.popup.workspace_dir_changed.connect(self._on_workspace_dir_changed)
        self.popup.tool_approval_decided.connect(self._on_tool_approval_decided)
        self.popup.tool_undo_requested.connect(self._on_tool_undo_requested)
        self.popup.question_answered.connect(self._on_question_answered)
        self.popup.update_restart_requested.connect(self._on_update_restart_requested)
        self.popup.set_hotkey_probe(self._probe_hotkey_for_ui)
        self.popup.set_topmost_ref_checker(self._has_visible_topmost_ref_window)
        app_icon = build_tray_icon()
        self.qt_app.setWindowIcon(app_icon)
        self.popup.setWindowIcon(app_icon)

        self._setup_tray()
        self._setup_hotkeys()
        self.popup.set_hotkey_conflicts(self._hotkey_conflicts)
        # 延迟 600ms 后台静默预热常驻 AGY 会话，免去首次提问 6~7 秒冷启动
        QTimer.singleShot(600, self._warmup_default_session)
        # 延迟 1.5s 静默清理过期历史截图（retention_days <= 0 则跳过）并校准过期开机自启命令
        QTimer.singleShot(1500, self._cleanup_old_screenshots)
        QTimer.singleShot(1800, self._sync_auto_start_registration)
        # 延迟 4s 静默检查 GitHub Releases 新版本（内置 6 小时冷却，不打扰首屏启动）
        QTimer.singleShot(4000, lambda: self.popup.check_updates_async(force=False))

    def _on_update_restart_requested(self) -> None:
        """更新脚本已分离启动：优雅释放系统热键、托盘与单实例锁并退出当前进程。"""
        self.quit()

    def _warmup_default_session(self) -> None:
        from providers import warmup_agy_session_async, warmup_codex_async

        if not self._exiting:
            warmup_agy_session_async(self.cfg)
            warmup_codex_async(self.cfg)

    def _setup_tray(self) -> None:
        from tray_menu import FluentTrayMenu

        self.tray = QSystemTrayIcon(build_tray_icon(), self.qt_app)
        self._update_tray_tooltip()

        self.tray_menu = FluentTrayMenu(
            smart_hotkey=self.cfg["hotkeys"]["toggle_popup"],
            region_hotkey=self.cfg["hotkeys"]["region_capture"],
            lang=self._lang,
            is_light=self._is_light_theme(),
        )
        self.tray_menu.open_popup_requested.connect(
            lambda: self.popup.open_with_context(source_label="手动打开", reset_chat=False)
        )
        self.tray_menu.open_settings_requested.connect(
            lambda: self.popup.open_settings(pane="general")
        )
        self.tray_menu.region_capture_requested.connect(self.trigger_region_capture)
        self.tray_menu.open_refboard_requested.connect(self._open_refboard)
        self.video_pin = None
        self.tray_menu.video_requested.connect(self._open_video_pin)
        self.tray_menu.open_screenshot_dir_requested.connect(self._open_screenshot_dir)
        self.tray_menu.quit_requested.connect(self.quit)

        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _update_tray_tooltip(self) -> None:
        from i18n import t

        self.tray.setToolTip(
            t(
                "tray_tooltip",
                self._lang,
                smart=self.cfg["hotkeys"]["smart_ask"],
                region=self.cfg["hotkeys"]["region_capture"],
                toggle=self.cfg["hotkeys"]["toggle_popup"],
            )
        )

    def _setup_hotkeys(self) -> None:
        if os.name != "nt":
            self._pynput_hk_bridge = _HotkeySignalBridge()
            self._pynput_hk_bridge.triggered.connect(self._handle_hotkey)
            self._pynput_hk_manager = PynputHotkeyManager(self._pynput_hk_bridge.triggered.emit)
            mapping: Dict[int, str] = {}
            for hk_id, key_name in HOTKEY_NAMES.items():
                spec = str((self.cfg.get("hotkeys") or {}).get(key_name) or "").strip()
                if not spec:
                    continue
                try:
                    mods, vk = parse_hotkey(spec)
                    mapping[hk_id] = normalize_hotkey_spec(spec)
                    self._registered_combos[hk_id] = (mods, vk)
                except ValueError as exc:
                    self._hotkey_conflicts.append(f"{spec}（{exc}）")
            if mapping:
                ok, err = self._pynput_hk_manager.start(mapping)
                if ok:
                    self._registered_ids = list(mapping.keys())
                else:
                    self._registered_combos.clear()
                    hint = (
                        "macOS 请在 系统设置 → 隐私与安全性 → 辅助功能 中授权 QuickAsk"
                        if sys.platform == "darwin"
                        else f"全局快捷键暂不可用（{err}）"
                    )
                    self._hotkey_conflicts.append(hint)
            return
        self._hk_filter = Win32HotkeyFilter(self._handle_hotkey)
        self.qt_app.installNativeEventFilter(self._hk_filter)
        user32 = ctypes.windll.user32

        for hk_id, key_name in HOTKEY_NAMES.items():
            spec = self.cfg["hotkeys"][key_name]
            try:
                mods, vk = parse_hotkey(spec)
            except ValueError as exc:
                self._hotkey_conflicts.append(f"{spec}（{exc}）")
                continue
            if user32.RegisterHotKey(None, hk_id, mods, vk):
                self._registered_ids.append(hk_id)
                self._registered_combos[hk_id] = (mods, vk)
            else:
                from i18n import t
                self._hotkey_conflicts.append(spec)
                self.tray.showMessage(
                    t("tray_hk_conflict_title", self._lang),
                    t("tray_hk_conflict_body", self._lang, spec=spec),
                    QSystemTrayIcon.MessageIcon.Warning,
                    4000,
                )

    def _probe_hotkey_for_ui(self, spec: str, role: str, other_spec: str = "") -> Dict[str, Any]:
        owned_map = self._paused_hotkey_combos if self._paused_hotkey_combos is not None else self._registered_combos
        owned = set(owned_map.values())
        pin = getattr(self, "video_pin", None)
        if pin:
            owned.update(pin.combos())
        ok, normalized, err = probe_hotkey_available(spec, owned, video=role.startswith("video_"))
        if ok and other_spec:
            try:
                if normalize_hotkey_spec(other_spec, video=role.startswith("video_")) == normalized:
                    ok = False
                    err = "两个全局快捷键不能相同" if self._lang != "en" else "Both global hotkeys cannot be the same."
            except ValueError:
                pass
        return {
            "ok": ok,
            "role": role,
            "normalized": normalized or spec,
            "error": err,
        }

    def _on_hotkey_recording_changed(self, active: bool) -> None:
        """录制快捷键期间临时反注册当前全局热键，避免按到原快捷键误触截屏/划词；结束立刻恢复并检查抢注。"""
        if os.name != "nt":
            mgr = getattr(self, "_pynput_hk_manager", None)
            if mgr is None:
                return
            if active:
                if self._paused_posix_specs is not None:
                    return
                self._paused_posix_specs = mgr.active_specs
                self._paused_hotkey_combos = dict(self._registered_combos)
                mgr.stop()
                self._registered_ids.clear()
                self._registered_combos.clear()
            else:
                if self._paused_posix_specs is None:
                    return
                to_restore = dict(self._paused_posix_specs)
                combos_restore = dict(self._paused_hotkey_combos or {})
                self._paused_posix_specs = None
                self._paused_hotkey_combos = None
                if to_restore:
                    ok, _ = mgr.start(to_restore)
                    if ok:
                        self._registered_ids = list(to_restore.keys())
                        self._registered_combos = combos_restore
            return
        pin = getattr(self, "video_pin", None)
        if pin and pin.player:
            if active:
                pin.unbind()
            elif not pin.bound:
                pin.restore()
        user32 = ctypes.windll.user32
        if active:
            if self._paused_hotkey_combos is not None:
                return
            self._paused_hotkey_combos = dict(self._registered_combos)
            for hk_id in list(self._registered_ids):
                user32.UnregisterHotKey(None, hk_id)
            self._registered_ids.clear()
            self._registered_combos.clear()
        else:
            if self._paused_hotkey_combos is None:
                return
            to_restore = dict(self._paused_hotkey_combos)
            self._paused_hotkey_combos = None
            failed_specs: list[str] = []
            for hk_id, (m, v) in to_restore.items():
                if user32.RegisterHotKey(None, hk_id, m, v):
                    self._registered_ids.append(hk_id)
                    self._registered_combos[hk_id] = (m, v)
                else:
                    key_name = HOTKEY_NAMES[hk_id]
                    spec = str((self.cfg.get("hotkeys") or {}).get(key_name) or "")
                    if spec:
                        failed_specs.append(spec)
            if failed_specs:
                for sp in failed_specs:
                    if sp not in self._hotkey_conflicts:
                        self._hotkey_conflicts.append(sp)
                self.popup.set_hotkey_conflicts(self._hotkey_conflicts)
                tip = (
                    f"Hotkey occupied while restoring: {', '.join(failed_specs)}"
                    if self._lang == "en"
                    else f"恢复全局快捷键时被其他软件占用：{'、'.join(failed_specs)}"
                )
                self.popup.set_status(tip)

    def _cleanup_old_screenshots(self) -> None:
        import tempfile
        from platform_utils import cleanup_old_screenshots, cleanup_old_temp_files

        try:
            days = int((self.cfg.get("capture") or {}).get("retention_days", 7))
        except (TypeError, ValueError):
            days = 7
        if days > 0:
            cleanup_old_screenshots(self.screenshot_dir, retention_days=days)
            tmp_root = Path(tempfile.gettempdir()) / "QuickAsk"
            cleanup_old_screenshots(tmp_root, retention_days=days)
            cleanup_old_temp_files(tmp_root / "pins", ("*.png",), retention_days=days)
            cleanup_old_temp_files(tmp_root / "refboard_export", ("*.png", "*.jpg", "*.webp"), retention_days=days)

    def _save_video_geometry(self, rect):
        video = dict(self.cfg.get("video", {}), geometry=rect)
        try:
            save_config_atomic(self.config_path, {**self.cfg, "video": video})
            self.cfg["video"] = video
        except OSError as exc:
            self.tray.showMessage("QuickAsk", str(exc))

    def _open_video_pin(self) -> None:
        from video_pin import VideoPin
        if self.video_pin is None:
            self.video_pin = VideoPin(self.tray, parse_hotkey, self.cfg.get("video", {}), self._save_video_geometry)
        self.video_pin.open(self._lang)

    def _handle_hotkey(self, hk_id: int) -> None:
        if hk_id not in HOTKEY_NAMES and getattr(self, "video_pin", None) and self.video_pin.handle(hk_id):
            return
        if hk_id == HOTKEY_ID_SMART:
            self.trigger_smart_ask()
        elif hk_id == HOTKEY_ID_REGION:
            self.trigger_region_capture()
        elif hk_id == HOTKEY_ID_TOGGLE and not (self._capturing_smart or self.overlay.isVisible()):
            self.popup.toggle_visibility()

    def _prepare_capture_hide(self, *, hide_popup: bool, hide_board: bool = True, hide_pins: bool = True) -> None:
        """截屏前统一暂隐主窗/画板/可见贴屏并收起缩放预览框，短等 DWM 完成刷新防止截入残影。"""
        import time

        hid_any = False
        if hide_popup and self.popup.isVisible():
            self.popup.stop_window_drag()
            self.popup.stop_window_resize()
            self.popup.hide()
            hid_any = True
        elif hasattr(self.popup, "stop_window_resize"):
            self.popup.stop_window_resize()

        if hide_board and getattr(self, "_refboard", None) is not None and self._refboard.isVisible():
            self._refboard.hide()
            hid_any = True

        hidden_pins: list[Any] = list(getattr(self, "_capture_hidden_pins", []))
        if hide_pins and getattr(self, "_pin_manager", None) is not None:
            for win in list(self._pin_manager.active_windows):
                try:
                    if win.isVisible():
                        win.hide()
                        if win not in hidden_pins:
                            hidden_pins.append(win)
                        hid_any = True
                except RuntimeError:
                    continue
        self._capture_hidden_pins = hidden_pins

        if hid_any and getattr(self, "qt_app", None) is not None:
            self.qt_app.processEvents()
            # Win11 DWM 窗口隐藏需要 1~2 帧合成刷新，短等 45ms 避免把淡出残影截入画面
            deadline = time.monotonic() + 0.045
            while time.monotonic() < deadline:
                self.qt_app.processEvents()
                time.sleep(0.01)

    def _restore_hidden_pins(self) -> None:
        pins = list(getattr(self, "_capture_hidden_pins", []))
        self._capture_hidden_pins = []
        for win in pins:
            try:
                if not win.isVisible():
                    win.show()
            except RuntimeError:
                continue

    def trigger_smart_ask(self) -> None:
        from capture import capture_selected_text_lossless, get_foreground_window_info

        # 防止快速连按 Alt+Q 重入破坏剪贴板备份
        if self._capturing_smart or self.overlay.isVisible():
            return
        self._capturing_smart = True
        try:
            fg = get_foreground_window_info()
            popup_visible = self.popup.isVisible()
            popup_is_fg = bool(popup_visible and fg.hwnd and fg.hwnd == int(self.popup.winId()))

            # 当 QuickAsk 置顶或正在聚焦时按 Alt+Q：不再吞掉，改为隐藏浮窗并拉起框选追图（追加到当前多图列表）
            if popup_is_fg:
                self._capture_return_to_popup = True
                self._capture_append_mode = True
                self._capture_return_to_board = bool(
                    getattr(self, "_refboard", None) is not None and self._refboard.isVisible()
                )
                self._prepare_capture_hide(hide_popup=True, hide_board=True, hide_pins=True)
                self.overlay.start_capture()
                return

            self._last_source_label = fg.display_label
            anchor = QCursor.pos()

            wait_ms = int(self.cfg["capture"].get("clipboard_wait_ms", 130))
            smart_vk = self._registered_combos.get(HOTKEY_ID_SMART, (0, 0))[1]
            selected = capture_selected_text_lossless(wait_ms=wait_ms, hotkey_vk=smart_vk)
            if selected:
                self.popup.open_with_context(
                    source_label=self._last_source_label,
                    selected_text=selected,
                    anchor=anchor,
                    reset_chat=not popup_visible,
                )
            else:
                # 若浮窗/画板/贴屏当前可见，先统一暂隐避免挡住截屏画面，截完自动恢复并追加新图
                self._capture_return_to_popup = popup_visible
                self._capture_append_mode = popup_visible
                self._capture_return_to_board = bool(
                    getattr(self, "_refboard", None) is not None and self._refboard.isVisible()
                )
                self._prepare_capture_hide(hide_popup=popup_visible, hide_board=True, hide_pins=True)
                self.overlay.start_capture()
        finally:
            self._capturing_smart = False

    def trigger_region_capture(self, *, default_action: str = "ask") -> None:
        from capture import get_foreground_window_info

        # 截屏期间防重入，杜绝连按热键套娃黑屏及覆盖原窗口恢复标记
        if self.overlay.isVisible() or self._capturing_smart:
            return
        popup_visible = self.popup.isVisible()
        board_visible = bool(getattr(self, "_refboard", None) is not None and self._refboard.isVisible())
        self._capture_return_to_popup = popup_visible
        self._capture_append_mode = popup_visible
        self._capture_return_to_board = bool(self._capture_return_to_board or board_visible)
        if not popup_visible:
            fg = get_foreground_window_info()
            self._last_source_label = fg.display_label
        self._prepare_capture_hide(hide_popup=popup_visible, hide_board=True, hide_pins=True)
        self.overlay.start_capture(default_action=default_action)

    def _is_light_theme(self) -> bool:
        return (self.cfg.get("ui") or {}).get("theme") == "light"

    def _ensure_pin_manager(self):
        if self._pin_manager is None:
            from pin_window import PinManager

            self._pin_manager = PinManager(lang=self._lang, is_light=self._is_light_theme(), parent=self.qt_app)
            self._pin_manager.ask_ai_requested.connect(self._on_ref_ask_ai)
            self._pin_manager.send_to_board_requested.connect(self._on_pin_send_to_board)
        return self._pin_manager

    def _ensure_refboard(self):
        if self._refboard is None:
            from refboard_window import RefBoardWindow

            self._refboard = RefBoardWindow(
                self.config_path,
                lang=self._lang,
                is_light=self._is_light_theme(),
            )
            self._refboard.setWindowIcon(build_tray_icon())
            self._refboard.ask_ai_requested.connect(self._on_ref_ask_ai)
            self._refboard.pop_pin_requested.connect(self._on_board_pop_pin)
            self._refboard.capture_to_board_requested.connect(self._on_board_capture_requested)
        return self._refboard

    def _open_refboard(self) -> None:
        board = self._ensure_refboard()
        board.open_board()

    def _on_board_capture_requested(self) -> None:
        if self.overlay.isVisible() or self._capturing_smart:
            return
        board = self._ensure_refboard()
        self._capture_return_to_board = board.isVisible()
        self.trigger_region_capture(default_action="board")

    def _on_pin_send_to_board(self, img_path: str) -> None:
        board = self._ensure_refboard()
        board.open_board()
        board.add_image_from_path(img_path)

    def _on_board_pop_pin(self, img_path: str) -> None:
        mgr = self._ensure_pin_manager()
        offset = (len(mgr.active_windows) % 6) * 26
        anchor = QCursor.pos() + QPoint(offset, offset)
        mgr.create_pin_from_path(img_path, anchor=anchor)

    def _has_visible_topmost_ref_window(self) -> bool:
        if self._refboard is not None and self._refboard.isVisible() and self._refboard.always_on_top:
            return True
        if self._pin_manager is not None:
            for win in self._pin_manager.active_windows:
                if win.isVisible() and win.always_on_top:
                    return True
        return False

    def _reassert_popup_above_topmost(self) -> None:
        if self.popup.isVisible() and self._has_visible_topmost_ref_window():
            self.popup.bring_to_front_native(elevate_above_topmost=True)

    def _on_ref_ask_ai(self, image_paths: list) -> None:
        valid = [str(p) for p in image_paths if p and Path(str(p)).is_file()]
        if not valid:
            return
        from i18n import t

        source = t("board_title", self._lang)
        above_topmost = self._has_visible_topmost_ref_window()
        was_visible = self.popup.isVisible()
        # 一次性批量传入所有图片路径，解决冷启动 _web_ready=False 时多图被覆盖丢失问题
        self.popup.open_with_context(
            source_label=source,
            image_path=valid[0],
            image_paths=valid,
            reset_chat=not was_visible,
            append_image=was_visible,
            center_screen=not was_visible,
            elevate_above_topmost=above_topmost,
        )
        # 即使画板或贴屏处于置顶态，发给 AI 提问时也确保聊天主窗立即置前可输入（下一 tick 护航防止菜单关闭反抢焦点）
        self.popup.bring_to_front_native(elevate_above_topmost=above_topmost)
        if above_topmost:
            QTimer.singleShot(0, self._reassert_popup_above_topmost)

    def _on_region_action_captured(self, action: str, img_path: str, anchor: QPoint) -> None:
        restore_board = self._capture_return_to_board
        restore_popup = self._capture_return_to_popup
        self._capture_return_to_board = False
        if action == "pin":
            self._capture_return_to_popup = False
            self._capture_append_mode = False
            self._restore_hidden_pins()
            if restore_popup and not self.popup.isVisible():
                self.popup.show()
            if restore_board and getattr(self, "_refboard", None) is not None:
                self._refboard.open_board()
            screen = QGuiApplication.screenAt(anchor) or QGuiApplication.primaryScreen()
            scr_dpr = float(screen.devicePixelRatio()) if screen is not None else 1.0
            self._ensure_pin_manager().create_pin_from_path(
                img_path,
                anchor=anchor,
                source_dpr=scr_dpr if scr_dpr > 1.0 else None,
            )
            return
        if action == "board":
            self._capture_return_to_popup = False
            self._capture_append_mode = False
            self._restore_hidden_pins()
            if restore_popup and not self.popup.isVisible():
                self.popup.show()
            board = self._ensure_refboard()
            board.open_board()
            board.add_image_from_path(img_path)
            return
        # action == "ask"：先恢复原可见贴屏与画板，再前置主窗进入提问
        self._restore_hidden_pins()
        if restore_board and getattr(self, "_refboard", None) is not None and not self._refboard.isVisible():
            self._refboard.show()
        self._on_region_captured(img_path, anchor)

    def _on_region_copied(self) -> None:
        from i18n import t
        from pin_window import show_floating_toast

        restore_board = self._capture_return_to_board
        restore_popup = self._capture_return_to_popup
        self._capture_return_to_board = False
        self._capture_return_to_popup = False
        self._capture_append_mode = False
        self._restore_hidden_pins()
        if restore_board and getattr(self, "_refboard", None) is not None and not self._refboard.isVisible():
            self._refboard.open_board()
        if restore_popup and not self.popup.isVisible():
            self.popup.bring_to_front_native()
        show_floating_toast(
            t("pin_copied_clipboard", self._lang),
            anchor=QCursor.pos(),
            duration_ms=850,
            is_light=self._is_light_theme(),
        )

    def _on_region_captured(self, img_path: str, anchor: QPoint) -> None:
        append_mode = self._capture_append_mode
        was_popup_visible = self._capture_return_to_popup
        self._capture_return_to_popup = False
        self._capture_append_mode = False
        self.popup.open_with_context(
            source_label=self._last_source_label,
            image_path=img_path,
            anchor=anchor,
            reset_chat=not append_mode,
            append_image=append_mode,
            preserve_position=bool(append_mode and was_popup_visible),
        )

    def _on_region_cancelled(self) -> None:
        should_restore = self._capture_return_to_popup
        restore_board = self._capture_return_to_board
        self._capture_return_to_popup = False
        self._capture_append_mode = False
        self._capture_return_to_board = False
        self._restore_hidden_pins()
        if restore_board and getattr(self, "_refboard", None) is not None and not self._refboard.isVisible():
            self._refboard.open_board()
        if should_restore and not self.popup.isVisible():
            self.popup.bring_to_front_native()

    def _on_send_requested(self, payload: Dict[str, Any]) -> None:
        from i18n import t
        from providers import ModelStreamWorker, extract_context_settings, extract_payload_image_paths

        if self._exiting:
            return
        self._stop_worker()
        send_payload = dict(payload)
        send_payload.pop("memory_text", None)
        send_payload["workspace_dir"] = str((self.cfg.get("agent") or {}).get("workspace_dir") or "")
        if not extract_context_settings(self.cfg)["history_turns"]:
            send_payload.pop("compaction_summary", None)
        if (self.cfg.get("context") or {}).get("memory_enabled") is True:
            try:
                send_payload["memory_text"] = self._read_memory()
            except ValueError as exc:
                self.popup.append_error(str(exc))
                self.popup.finish_response()
                return
        if send_payload.get("screen_share") and not extract_payload_image_paths(send_payload):
            live_img = self.popup.capture_screen_excluding_self(self.screenshot_dir)
            if live_img:
                send_payload["image_path"] = live_img
                send_payload["image_paths"] = [live_img]
            else:
                self.popup.set_status(t("screen_share_failed", self._lang))

        req_id = self._active_request_id
        worker = ModelStreamWorker(
            self.cfg,
            send_payload,
            request_id=req_id,
            parent=self.qt_app,
            undo_manager=self.undo_manager,
        )
        worker.step_changed.connect(self._on_worker_step)
        worker.usage_received.connect(self._on_usage_received)
        worker.response_info.connect(self._on_response_info)
        worker.delta_received.connect(self._on_worker_delta)
        worker.tool_event.connect(self._on_worker_tool_event)
        worker.tool_approval_requested.connect(self._on_worker_tool_approval)
        worker.question_requested.connect(self._on_worker_question_requested)
        worker.error_received.connect(self._on_worker_error)
        worker.finished_with_status.connect(self._on_worker_finished_status)
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        self._worker = worker
        worker.start()

    def _on_compact_requested(self, payload: Dict[str, Any]) -> None:
        if self._exiting:
            return
        from history_store import normalize_compaction
        from providers import ConversationCompactWorker

        self._stop_worker()
        sid = str(payload.get("id") or "").strip()
        messages = payload.get("messages")
        if not sid or not isinstance(messages, list):
            return
        compact = normalize_compaction(payload.get("compaction"), len(messages))
        covered = compact["covered"] if compact else 0
        transcript = []
        end = covered
        complete_length = 0
        for index, message in enumerate(messages[covered:], start=covered + 1):
            if not isinstance(message, dict) or message.get("isError") or message.get("is_error"):
                continue
            role, text = message.get("role"), message.get("text")
            if role not in ("user", "assistant") or not isinstance(text, str) or not text.strip():
                continue
            if not transcript and role != "user":
                continue
            transcript.append(f"{role}: {text.strip()}")
            if role == "assistant":
                end = index
                complete_length = len(transcript)
        if end == covered:
            msg = "No new completed turns to compact." if self._lang == "en" else "没有可压缩的新完整对话。"
            self.popup._run_js("onCompactResult", {"id": sid, "error": msg})
            return

        worker = ConversationCompactWorker(
            self.cfg,
            str(payload.get("model") or ""),
            "\n\n".join(transcript[:complete_length]),
            compact["summary"] if compact else "",
            request_id=self._active_request_id,
            parent=self.qt_app,
        )
        worker.step_changed.connect(self._on_worker_step)
        worker.usage_received.connect(self._on_usage_received)
        worker.compacted.connect(
            lambda req, summary, error: self._on_compaction_finished(req, payload, end, summary, error)
        )
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        self._compact_session_id = sid
        self._worker = worker
        worker.start()

    def _on_compaction_finished(
        self, req_id: int, payload: Dict[str, Any], covered: int, summary: str, error: str
    ) -> None:
        from history_store import normalize_compaction

        if req_id != self._active_request_id:
            return
        sid = self._compact_session_id
        self._compact_session_id = ""
        msgs = payload.get("messages") if isinstance(payload.get("messages"), list) else []
        raw_compact = {"summary": summary, "covered": covered}
        compact = normalize_compaction(raw_compact, len(msgs))
        if not error:
            if not compact:
                error = (
                    "Generated summary was invalid and was not saved."
                    if self._lang == "en"
                    else "生成的对话摘要无效，已保留原有摘要。"
                )
            elif not self._on_save_session({**payload, "compaction": compact}):
                error = "Could not save the conversation summary." if self._lang == "en" else "保存对话摘要失败。"
            # Return the full in-memory offset. Only the persisted copy is rebased to 120 messages.
        self.popup._run_js("onCompactResult", {
            "id": sid,
            "compaction": compact if not error else {},
            "error": error,
        })

    def _on_usage_received(self, provider: str, usage: dict) -> None:
        try:
            self.history_store.record_usage(provider, usage)
        except (sqlite3.Error, OSError) as exc:
            self.popup.set_status(f"Usage / 用量记录失败 · {exc}")
            return
        self.popup._run_js("onUsageChanged", provider)

    def _on_response_info(self, req_id: int, info: dict) -> None:
        if req_id == self._active_request_id:
            self.popup._run_js("onResponseInfo", info)

    def _on_worker_step(self, req_id: int, step_idx: int, visible: bool) -> None:
        if req_id == self._active_request_id:
            self.popup.set_step(step_idx, visible)

    def _on_worker_delta(self, req_id: int, delta: str) -> None:
        if req_id == self._active_request_id:
            self.popup.append_assistant_delta(delta)

    def _on_worker_tool_event(self, req_id: int, ev: Dict[str, Any]) -> None:
        if req_id == self._active_request_id:
            self.popup.emit_tool_event(ev)

    def _on_worker_tool_approval(self, req_id: int, req: Dict[str, Any]) -> None:
        if req_id == self._active_request_id:
            self.popup.emit_tool_approval(req)

    def _on_worker_question_requested(self, req_id: int, req: Dict[str, Any]) -> None:
        if req_id == self._active_request_id:
            self.popup.emit_question_request(req)

    def _on_agent_mode_changed(self, enabled: bool) -> None:
        self.cfg.setdefault("agent", {})["enabled"] = bool(enabled)
        try:
            save_config_atomic(self.config_path, self.cfg)
        except OSError:
            pass

    def _on_workspace_dir_changed(self, path_str: str) -> None:
        from agent_tools import SandboxViolationError, recent_workspace_dirs, resolve_workspace_root
        from i18n import t

        if any(
            worker is not None and worker.isRunning() and worker.payload.get("agent_mode")
            for worker in (self._worker, *self._retiring_workers)
        ):
            self.popup.set_status(t("workspace_switch_busy", self._lang))
            return

        try:
            workspace_dir = str(resolve_workspace_root(path_str))
        except SandboxViolationError:
            self.popup.set_status(t("workspace_root_blocked", self._lang))
            return
        except (OSError, ValueError, RuntimeError):
            self.popup.set_status(t("workspace_unavailable", self._lang, path=path_str))
            return

        agent_cfg = self.cfg.get("agent") or {}
        candidate = {
            **agent_cfg,
            "workspace_dir": workspace_dir,
            "recent_workspaces": recent_workspace_dirs(agent_cfg, selected=workspace_dir),
        }
        try:
            save_config_atomic(self.config_path, {**self.cfg, "agent": candidate})
        except OSError as exc:
            self.popup.set_status(t("workspace_save_failed", self._lang, err=exc))
            return
        self.cfg["agent"] = candidate
        self.popup._run_js("onWorkspaceDirChanged", workspace_dir)

    def _on_tool_approval_decided(self, call_id: str, approved: bool) -> None:
        from i18n import t

        worker = self._worker
        if worker is not None and worker.isRunning() and call_id.startswith(f"{self._active_request_id}:"):
            worker.resolve_tool_approval(call_id, approved)
        else:
            self.popup.set_status(t("workspace_approval_expired", self._lang))

    def _on_tool_undo_requested(self, call_id: str) -> None:
        workspace = str((self.cfg.get("agent") or {}).get("workspace_dir") or "")
        res = self.undo_manager.undo(call_id, lang=self._lang, workspace_dir=workspace)
        self.popup.emit_tool_undo_result(res)

    def _on_question_answered(self, call_id: str, answer_json: str) -> None:
        from i18n import t

        try:
            answer = json.loads(answer_json) if answer_json else {}
            if not isinstance(answer, dict):
                answer = {"skipped": True}
        except Exception:
            answer = {"skipped": True}
        worker = self._worker
        if worker is not None and worker.isRunning() and call_id.startswith(f"{self._active_request_id}:"):
            worker.resolve_question(call_id, answer)
        else:
            self.popup.set_status(t("workspace_approval_expired", self._lang))

    def _on_worker_error(self, req_id: int, error_text: str) -> None:
        if req_id == self._active_request_id:
            self.popup.append_error(error_text)

    def _on_worker_finished_status(self, req_id: int, status_text: str) -> None:
        if req_id == self._active_request_id:
            self.popup.finish_response(status_text)

    def _cleanup_worker(self, worker: Any) -> None:
        if self._worker is worker:
            self._worker = None
        if worker in self._retiring_workers:
            self._retiring_workers.remove(worker)
        worker.deleteLater()

    def _stop_worker(self, wait_ms: int = 0) -> None:
        # 每次取消立即递增 request_id，确保任何延迟到达的旧线程信号被丢弃，彻底消除串台
        self._active_request_id += 1
        self._compact_session_id = ""
        worker = getattr(self, "_worker", None)
        self._worker = None
        if worker is not None:
            try:
                worker.cancel()
            except Exception:
                pass
            try:
                if worker.isRunning():
                    if worker not in self._retiring_workers:
                        self._retiring_workers.append(worker)
                    if wait_ms > 0:
                        worker.wait(wait_ms)
            except RuntimeError:
                pass

    def _on_theme_changed(self, theme: str) -> None:
        mode = "light" if theme == "light" else "dark"
        self.cfg.setdefault("ui", {})["theme"] = mode
        is_light = mode == "light"
        if hasattr(self, "tray_menu"):
            self.tray_menu.set_theme(is_light)
        if self._pin_manager is not None:
            self._pin_manager.set_theme(is_light)
        if self._refboard is not None:
            self._refboard.set_theme(is_light)
        try:
            save_config_atomic(self.config_path, self.cfg)
        except OSError as exc:
            lang = self.cfg.get("ui", {}).get("lang", "zh")
            msg = f"Failed to save theme: {exc}" if lang == "en" else f"保存主题失败：{exc}"
            self.popup.set_status(msg)

    def _on_pin_changed(self, pinned: bool) -> None:
        self.cfg.setdefault("ui", {})["pinned"] = bool(pinned)
        try:
            save_config_atomic(self.config_path, self.cfg)
        except OSError:
            pass

    def _on_ocean_counts_changed(self, shark_count: int, fish_count: int) -> None:
        ui_block = self.cfg.setdefault("ui", {})
        ui_block["shark_count"] = max(0, min(5, int(shark_count)))
        ui_block["fish_count"] = max(0, min(80, int(fish_count)))
        try:
            save_config_atomic(self.config_path, self.cfg)
        except OSError:
            pass

    def _on_bg_scene_changed(self, scene: str, params_json: str) -> None:
        from providers import VALID_BG_SCENES, normalize_bg_params

        ui_block = self.cfg.setdefault("ui", {})
        sc = str(scene or "ocean").strip().lower()
        if sc in VALID_BG_SCENES:
            ui_block["bg_scene"] = sc
        try:
            parsed = json.loads(params_json) if params_json else None
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            merged = dict(ui_block.get("bg_params") or {})
            for k, v in parsed.items():
                if isinstance(v, dict):
                    merged[k] = {**(merged.get(k) if isinstance(merged.get(k), dict) else {}), **v}
            ui_block["bg_params"] = normalize_bg_params(merged)
        try:
            save_config_atomic(self.config_path, self.cfg)
        except OSError:
            pass

    def _rebind_hotkeys(
        self,
        bindings: Dict[int, Tuple[str, str, bool]],
    ) -> Tuple[bool, str, str]:
        """按配置批量重绑，未改动的既有冲突不阻止保存其他设置。"""
        mapping = {}
        combos = {}
        for hk_id, (spec, field, strict) in bindings.items():
            try:
                mapping[hk_id] = normalize_hotkey_spec(spec)
                combos[hk_id] = parse_hotkey(mapping[hk_id])
            except ValueError as exc:
                if strict:
                    return False, field, str(exc)
        old_combos = dict(self._registered_combos)
        if old_combos == combos and set(self._registered_ids) == set(combos):
            return True, "", ""
        if os.name != "nt":
            mgr = self._pynput_hk_manager
            if mgr is None:
                return True, "", ""
            previous = mgr.active_specs
            ok, err = mgr.start(mapping)
            if not ok:
                changed = next((field for _, field, strict in bindings.values() if strict), None)
                if changed:
                    mgr.start(previous)
                    return False, changed, err
            self._registered_ids = list(combos) if ok else []
            self._registered_combos = combos if ok else {}
            self._hotkey_conflicts = [] if ok else [err]
            self.popup.set_hotkey_conflicts(self._hotkey_conflicts)
            return True, "", ""

        user32 = ctypes.windll.user32
        for hk_id in list(self._registered_ids):
            user32.UnregisterHotKey(None, hk_id)
        self._registered_ids.clear()
        self._registered_combos.clear()

        def _restore_old() -> None:
            for hk_id in list(self._registered_ids):
                user32.UnregisterHotKey(None, hk_id)
            self._registered_ids.clear()
            self._registered_combos.clear()
            for hk_id, (m, v) in old_combos.items():
                if user32.RegisterHotKey(None, hk_id, m, v):
                    self._registered_ids.append(hk_id)
                    self._registered_combos[hk_id] = (m, v)

        new_conflicts: list[str] = []
        for hk_id, combo in combos.items():
            spec, field, strict = bindings[hk_id]
            if user32.RegisterHotKey(None, hk_id, *combo):
                self._registered_ids.append(hk_id)
                self._registered_combos[hk_id] = combo
            elif strict:
                _restore_old()
                msg = (f"Global hotkey {spec} is occupied by another app." if self._lang == "en"
                       else f"全局快捷键 {spec} 已被其他软件占用，请换一个组合")
                return False, field, msg
            else:
                new_conflicts.append(spec)

        self._hotkey_conflicts = new_conflicts
        self.popup.set_hotkey_conflicts(new_conflicts)
        return True, "", ""

    def _on_handoff_requested(self, payload: Dict[str, Any]) -> None:
        from providers import launch_handoff

        # 把当前对话或草稿自动复制到剪贴板，切到对应主 App 后直接 Ctrl+V 继续（过滤错误卡片）
        msgs = payload.get("messages") or []
        draft = (payload.get("draft") or "").strip()
        lines = [
            f"{m.get('role', 'user')}: {m.get('text', '')}"
            for m in msgs
            if m.get("text") and not m.get("isError") and not m.get("is_error")
        ]
        summary = payload.get("compaction_summary")
        if isinstance(summary, str) and summary.strip():
            label = "Conversation summary" if self._lang == "en" else "对话摘要"
            lines.insert(0, f"{label}\n{summary.strip()}")
        if draft:
            lines.append(draft)
        if lines:
            self.qt_app.clipboard().setText("\n\n".join(lines))
        tip = launch_handoff(self.cfg, payload)
        self.popup.set_status(tip)

    def _open_config_file(self) -> None:
        from platform_utils import open_text_file

        try:
            open_text_file(self.config_path)
        except OSError as exc:
            self.popup.set_status(str(exc))

    def _open_config_dir(self) -> None:
        from platform_utils import open_path_in_shell

        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            open_path_in_shell(self.config_path.parent)
        except OSError as exc:
            self.popup.set_status(str(exc))

    def _read_memory(self) -> str:
        path = self.config_path.parent / "memory.md"
        try:
            with path.open("r", encoding="utf-8-sig") as file:
                text = file.read(MAX_MEMORY_CHARS + 1)
        except FileNotFoundError:
            return ""
        except (OSError, UnicodeError) as exc:
            label = "Could not read memory.md" if self._lang == "en" else "无法读取 memory.md"
            raise ValueError(f"{label}\n{exc}") from exc
        if len(text) > MAX_MEMORY_CHARS:
            message = (
                f"Shorten memory.md to {MAX_MEMORY_CHARS} characters before sending."
                if self._lang == "en" else f"请将 memory.md 缩短至 {MAX_MEMORY_CHARS} 字符以内后再发送。"
            )
            raise ValueError(message)
        return text.strip()

    def _open_memory_file(self) -> None:
        from platform_utils import open_text_file

        path = self.config_path.parent / "memory.md"
        try:
            try:
                with path.open("x", encoding="utf-8"):
                    pass
            except FileExistsError:
                pass
            open_text_file(path)
        except OSError as exc:
            label = "Could not open memory.md" if self._lang == "en" else "无法打开 memory.md"
            self.popup.set_status(f"{label}\n{exc}")

    def _on_default_model_changed(self, model_id: str) -> None:
        """主界面下拉菜单切换模型时即时持久化到 config.json，防止重启回退。"""
        from providers import set_default_model_in_config

        candidate = json.loads(json.dumps(self.cfg))
        ok, _label = set_default_model_in_config(candidate, model_id)
        if not ok:
            return
        try:
            save_config_atomic(self.config_path, candidate)
        except OSError:
            return
        self.cfg.clear()
        self.cfg.update(candidate)
        from providers import warmup_codex_async
        warmup_codex_async(self.cfg, selected_only=True)

    def _sync_auto_start_registration(self) -> None:
        from platform_utils import sync_auto_start_command_if_enabled

        try:
            sync_auto_start_command_if_enabled(BASE_DIR, config_path=self.config_path)
        except Exception:
            pass

    def _on_save_session(self, payload: Dict[str, Any]) -> bool:
        sid = str(payload.get("id") or "").strip()
        msgs = payload.get("messages") if isinstance(payload.get("messages"), list) else []
        if not sid or not msgs:
            return False
        return self.history_store.upsert_session(
            sid,
            msgs,
            model=str(payload.get("model") or ""),
            source=str(payload.get("source") or ""),
            title=str(payload.get("title") or ""),
            compaction=payload.get("compaction"),
        )

    def _on_list_sessions(self, query: str) -> None:
        items = self.history_store.list_sessions(query=query, limit=80)
        self.popup._run_js("onHistoryList", {"query": query, "items": items})

    def _on_load_session(self, session_id: str) -> None:
        sess = self.history_store.get_session(session_id)
        if sess is not None:
            self.popup._run_js("onHistoryLoaded", sess)

    def _on_delete_session(self, session_id: str) -> None:
        from codex_session import POOL
        ok = self.history_store.delete_session(session_id)
        if ok:
            POOL.forget(session_id)
        if ok and session_id == self._compact_session_id:
            self._stop_worker()
        self.popup._run_js("onHistoryDeleted", {"ok": ok, "id": session_id})

    def _on_clear_sessions(self) -> None:
        from codex_session import POOL
        removed = self.history_store.clear_all()
        if removed is not None:
            POOL.forget()
        if removed is not None and self._compact_session_id:
            self._stop_worker()
        self.popup._run_js("onHistoryCleared", {"ok": removed is not None, "count": removed})

    def _on_save_settings(self, data: Dict[str, Any]) -> None:
        from providers import (
            ensure_scanned_model_config,
            extract_appearance_settings,
            extract_assistant_settings,
            extract_context_settings,
            resolve_available_models,
        )

        # 保存前确保先恢复处于暂停态的录制热键
        if self._paused_hotkey_combos is not None:
            self._on_hotkey_recording_changed(False)

        # 1. 热键合法性与系统占用预检：仅对本次实际改动的热键严格拦截，未改动的既有冲突热键不阻断保存主题等其他设置
        previous = {}
        bindings = {}
        pin = getattr(self, "video_pin", None)
        owned = set(self._registered_combos.values())
        if pin:
            owned.update(pin.combos())
        for hk_id, field, default in (
            (HOTKEY_ID_SMART, "hotkey_smart", DEFAULT_HOTKEY_SMART),
            (HOTKEY_ID_REGION, "hotkey_region", DEFAULT_HOTKEY_REGION),
            (HOTKEY_ID_TOGGLE, "hotkey_toggle", DEFAULT_HOTKEY_TOGGLE),
        ):
            old = str(self.cfg["hotkeys"].get(HOTKEY_NAMES[hk_id]) or default).strip()
            previous[hk_id] = (old, field, False)
            spec = str(data.get(field) or old).strip()
            ok, norm, err = probe_hotkey_available(spec, owned)
            try:
                old_norm = normalize_hotkey_spec(old)
            except ValueError:
                old_norm = old
            changed = (norm or spec) != old_norm
            if not ok and changed:
                self.popup._run_js("onSettingsSaveError", {"field": field, "message": err})
                return
            norm = norm or old
            if any(norm == other for other, _, _ in bindings.values()):
                msg = "Global hotkeys must be distinct." if self._lang == "en" else "全局快捷键不能相同"
                self.popup._run_js("onSettingsSaveError", {"field": field, "message": msg})
                return
            bindings[hk_id] = (norm, field, changed)

        # 2. 在深拷贝副本上构建新配置并原子落盘，失败时不污染内存状态
        candidate_cfg = json.loads(json.dumps(self.cfg))
        from video_pin import DEFAULTS
        old_video = self.cfg.get("video", {})
        video = dict(old_video)
        if os.name == "nt":
            used = {value[0] for value in bindings.values()}
            for field, default in DEFAULTS.items():
                old_value = old_video.get(field, default)
                value = data.get(field, old_value)
                if isinstance(default, int):
                    low, high = (1, 120) if field == "video_seconds" else (20, 100)
                    if type(value) is not int or not low <= value <= high:
                        self.popup._run_js("onSettingsSaveError", {"field": field, "message": f"{low} – {high}"})
                        return
                    video[field] = value
                    continue
                ok, norm, err = probe_hotkey_available(str(value), owned, video=True)
                if not norm or (not ok and value != old_value) or norm in used:
                    msg = "Duplicate hotkey" if self._lang == "en" else "全局快捷键不能相同"
                    self.popup._run_js("onSettingsSaveError", {"field": field, "message": err or msg})
                    return
                video[field] = norm
                used.add(norm)
            candidate_cfg["video"] = video
        if isinstance(data.get("assistant"), dict):
            candidate_cfg["assistant"] = data["assistant"]
            normalized_asst = extract_assistant_settings(candidate_cfg)
            candidate_cfg["assistant"] = normalized_asst
            # 同步清理老顶层 system_prompt 避免覆盖新角色配置
            cur_pid = normalized_asst["persona"]
            candidate_cfg["system_prompt"] = normalized_asst["custom_prompts"].get(cur_pid, "")
        elif "system_prompt" in data:
            candidate_cfg["system_prompt"] = str(data["system_prompt"] or "").strip()
        if "proxy_label" in data:
            candidate_cfg["proxy_label"] = str(data["proxy_label"] or "").strip()
        if "lang" in data and data["lang"] in ("zh", "en"):
            candidate_cfg.setdefault("ui", {})["lang"] = data["lang"]
        if "theme" in data and data["theme"] in ("dark", "light"):
            candidate_cfg.setdefault("ui", {})["theme"] = data["theme"]

        ui_block = candidate_cfg.setdefault("ui", {})
        threshold = data.get("low_balance")
        if type(threshold) in (int, float) and 0 <= threshold <= 1000000:
            ui_block["low_balance"] = threshold
        if isinstance(data.get("instant"), bool):
            ui_block["instant"] = data["instant"]
        for app_key in ("opacity", "font_size", "accent_color", "text_contrast", "ocean_bg", "bg_scene", "bg_params", "density", "shark_count", "fish_count", "greetings"):
            if app_key in data:
                ui_block[app_key] = data[app_key]
        normalized_app = extract_appearance_settings(candidate_cfg)
        ui_block.update(normalized_app)
        if "screenshot_dir" in data and str(data["screenshot_dir"]).strip():
            candidate_cfg.setdefault("capture", {})["screenshot_dir"] = str(data["screenshot_dir"]).strip()
        if "retention_days" in data:
            try:
                candidate_cfg.setdefault("capture", {})["retention_days"] = max(0, min(365, int(data["retention_days"])))
            except (TypeError, ValueError):
                pass

        ctx_block = candidate_cfg.setdefault("context", {})
        if isinstance(data.get("memory_enabled"), bool):
            ctx_block["memory_enabled"] = data["memory_enabled"]
        if "history_turns" in data:
            try:
                ctx_block["history_turns"] = max(0, min(30, int(data["history_turns"])))
            except (TypeError, ValueError):
                pass
        if "max_tokens" in data:
            try:
                ctx_block["max_tokens"] = max(0, min(128000, int(data["max_tokens"])))
            except (TypeError, ValueError):
                pass

        for hk_id, (spec, _, _) in bindings.items():
            candidate_cfg["hotkeys"][HOTKEY_NAMES[hk_id]] = spec

        # 同步持久化选中的模型（支持免 Key 本地扫描模型自动接入）
        sel_model = str(data.get("selected_model") or "").strip()
        if sel_model:
            ensure_scanned_model_config(
                candidate_cfg,
                sel_model,
                label=str(data.get("selected_model_label") or ""),
                source_type=str(data.get("selected_model_source") or ""),
            )

        # 3. 实时重绑全局热键（免重启生效；未变更的已有冲突热键不阻断保存其他设置）
        rebind_video = pin and pin.player and any(video[k] != old_video.get(k, DEFAULTS[k])
                                                  for k in ("video_toggle", "video_pass", "video_back", "video_forward", "video_next"))
        if rebind_video:
            pin.unbind()
        ok_rebind, err_field, err_msg = self._rebind_hotkeys(bindings)
        if ok_rebind and rebind_video:
            failed = pin.bind(video)
            if failed:
                self._rebind_hotkeys(previous)
                ok_rebind, err_field, err_msg = False, failed, f"{video[failed]} unavailable"
        if not ok_rebind:
            if rebind_video:
                pin.restore()
            self.popup._run_js("onSettingsSaveError", {"field": err_field, "message": err_msg})
            return

        # 4. 原子写入磁盘（失败时安全回滚热键并返回可读错误，避免保存按钮卡死）
        try:
            save_config_atomic(self.config_path, candidate_cfg)
        except OSError as exc:
            if rebind_video:
                pin.unbind()
            self._rebind_hotkeys(previous)
            if rebind_video:
                pin.restore()
            lang = candidate_cfg.get("ui", {}).get("lang", "zh")
            msg = (
                f"Failed to write config.json: {exc}"
                if lang == "en"
                else f"写入配置文件失败（请检查目录权限）：{exc}"
            )
            self.popup._run_js("onSettingsSaveError", {"field": "", "message": msg})
            return

        # 5. 原地提交内存配置，保持 self.cfg / self.popup.cfg 引用一致
        from i18n import resolve_lang, t

        self.cfg.clear()
        self.cfg.update(candidate_cfg)
        if pin:
            pin.configure(video)
        self._lang = resolve_lang(self.cfg)
        self.screenshot_dir = Path(self.cfg["capture"]["screenshot_dir"]).expanduser()
        self.overlay.screenshot_dir = self.screenshot_dir
        self.overlay.set_language(self._lang)

        if hasattr(self, "tray_menu"):
            self.tray_menu.update_hotkeys(bindings[HOTKEY_ID_TOGGLE][0], bindings[HOTKEY_ID_REGION][0])
            self.tray_menu.set_language(self._lang)
            self.tray_menu.set_theme(self._is_light_theme())
        if self._pin_manager is not None:
            self._pin_manager.set_language(self._lang)
            self._pin_manager.set_theme(self._is_light_theme())
        if self._refboard is not None:
            self._refboard.set_language(self._lang)
            self._refboard.set_theme(self._is_light_theme())
        if hasattr(self, "tray"):
            self._update_tray_tooltip()

        ctx_vals = extract_context_settings(self.cfg)
        app_vals = extract_appearance_settings(self.cfg)
        asst_vals = extract_assistant_settings(self.cfg)
        models = resolve_available_models(self.cfg)
        default_model = (
            self.cfg.get("default_model")
            or (self.cfg.get("agy") or {}).get("default_model")
            or (models[0]["id"] if models else "")
        )
        want_restart = bool(data.get("restart", False))

        self.popup._run_js("onSettingsSaved", {
            "video_enabled": os.name == "nt",
            **({key: video[key] for key in DEFAULTS} if os.name == "nt" else {}),
            "system_prompt": self.cfg.get("system_prompt", ""),
            "assistant": asst_vals,
            "screenshot_dir": self.cfg.get("capture", {}).get("screenshot_dir", ""),
            "retention_days": int((self.cfg.get("capture") or {}).get("retention_days", 7)),
            "lang": self._lang,
            "theme": self.cfg["ui"].get("theme", "dark"),
            "history_turns": ctx_vals["history_turns"],
            "memory_enabled": (self.cfg.get("context") or {}).get("memory_enabled") is True,
            "max_tokens": ctx_vals["max_tokens"],
            "opacity": app_vals["opacity"],
            "font_size": app_vals["font_size"],
            "accent_color": app_vals["accent_color"],
            "text_contrast": app_vals["text_contrast"],
            "ocean_bg": app_vals["ocean_bg"],
            "bg_scene": app_vals["bg_scene"],
            "bg_params": app_vals["bg_params"],
            "density": app_vals["density"],
            "shark_count": app_vals["shark_count"],
            "fish_count": app_vals["fish_count"],
            "greetings": app_vals["greetings"],
            **{field: spec for spec, field, _ in bindings.values()},
            "instant": ui_block.get("instant") is True,
            "low_balance": ui_block.get("low_balance", 0),
            "models": models,
            "default_model": default_model,
            "restarting": want_restart,
        })
        self.popup.check_network_async(show_toast=False)

        if want_restart:
            QTimer.singleShot(320, self.restart_app)
        else:
            self.popup.set_status(t("settings_saved", self._lang))

    def _on_quick_add_provider(self, data: Dict[str, Any]) -> None:
        """图形化快速添加模型通道：原子保存并立即刷新前端可用模型列表。"""
        from i18n import t
        from providers import quick_add_provider_config, resolve_available_models

        candidate = json.loads(json.dumps(self.cfg))
        ok, msg_or_label, _entry = quick_add_provider_config(candidate, data)
        if not ok:
            self.popup._run_js("onQuickAddProviderResult", {"ok": False, "error": msg_or_label})
            return

        try:
            save_config_atomic(self.config_path, candidate)
        except OSError as exc:
            self.popup._run_js("onQuickAddProviderResult", {"ok": False, "error": str(exc)})
            return

        self.cfg.clear()
        self.cfg.update(candidate)
        models = resolve_available_models(self.cfg)
        default_model = self.cfg.get("default_model") or (models[0]["id"] if models else "")
        self.popup._run_js("onQuickAddProviderResult", {
            "ok": True,
            "models": models,
            "default_model": default_model,
            "message": t("provider_added", self._lang, label=msg_or_label),
        })

    def _on_chatgpt_plan(self, action: str) -> None:
        import threading
        import webbrowser
        import chatgpt_plan

        if action == "usage":
            webbrowser.open(chatgpt_plan.USAGE)
            return
        if action == "cancel":
            if self._plan_cancel:
                self._plan_cancel.set()
            return
        if action == "codex_efforts":
            from codex_session import POOL
            from providers import _codex_environment, _hidden_subprocess_kwargs
            import shutil

            options = self.cfg.get("providers", {}).get("codex_cli", {})
            exe = options.get("exe_path") or shutil.which("codex")
            if exe and not getattr(self, "_reading_efforts", False):
                self._reading_efforts = True

                def levels():
                    POOL.scan(exe, _codex_environment(options), _hidden_subprocess_kwargs())
                    return POOL.efforts

                def done(data):
                    self._reading_efforts = False
                    self.popup._run_js("onCodexEfforts", data or {})

                self.popup._run_async(levels, done)
            return
        if self._plan_cancel or action not in ("status", "login", "new", "refresh", "logout", "welcome"):
            return
        cancel = self._plan_cancel = threading.Event()

        def finish(result):
            self._plan_cancel = None
            if not isinstance(result, dict):
                result = {"error": "ChatGPT connection failed"}
            rows = result.pop("catalog", None)
            if rows is not None:
                try:
                    self._sync_plan_models(rows)
                except (ValueError, OSError):
                    result["error"] = "无法保存模型 / Failed to save models"
            self.popup._run_js("onChatGPTPlan", result)

        self.popup._run_async(lambda: chatgpt_plan.action(action, cancel), finish)

    def _sync_plan_models(self, rows):
        from providers import resolve_available_models

        candidate = json.loads(json.dumps(self.cfg))
        previous = candidate.get("models") or [
            dict(m, provider="agy") for m in candidate.get("agy", {}).get("models", [])]
        candidate["models"] = [m for m in previous if m.get("provider") != "chatgpt_plan"] + rows
        providers = candidate.setdefault("providers", {})
        if rows:
            providers["chatgpt_plan"] = {"type": "chatgpt_plan", "label": "ChatGPT"}
        else:
            providers.pop("chatgpt_plan", None)
        models = resolve_available_models(candidate)
        current = candidate.get("default_model", "")
        if current.startswith("chatgpt:") and not any(m["id"] == current for m in models):
            candidate["default_model"] = ""
        save_config_atomic(self.config_path, candidate)
        self.cfg.clear()
        self.cfg.update(candidate)
        self.popup._run_js("onScannedModelsApplied", {
            "ok": True, "models": models, "default_model": candidate.get("default_model", "")})

    def _on_apply_scanned_models(self, data: Dict[str, Any]) -> None:
        """一键适配扫描到的模型（支持全部一键导入或单击即用），原子保存并立即同步前端。"""
        from i18n import t
        from providers import auto_adapt_scanned_models, resolve_available_models

        items = data.get("models") if isinstance(data.get("models"), list) else []
        switch_to_id = str(data.get("switch_to_id") or "").strip()
        mode = str(data.get("mode") or ("single" if switch_to_id else "all"))

        candidate = json.loads(json.dumps(self.cfg))
        added_count, active_default, added_labels = auto_adapt_scanned_models(
            candidate,
            items,
            switch_to_id=switch_to_id,
        )

        # 若既无新增也无切换变化，直接提示已就绪
        if added_count == 0 and active_default == str(self.cfg.get("default_model") or "").strip():
            self.popup._run_js("onScannedModelsApplied", {
                "ok": True,
                "added_count": 0,
                "models": resolve_available_models(self.cfg),
                "default_model": active_default,
                "message": t("models_adapt_none", self._lang),
            })
            return

        try:
            save_config_atomic(self.config_path, candidate)
        except OSError as exc:
            self.popup._run_js("onScannedModelsApplied", {"ok": False, "error": str(exc)})
            return

        self.cfg.clear()
        self.cfg.update(candidate)
        models = resolve_available_models(self.cfg)
        from providers import warmup_codex_async
        warmup_codex_async(self.cfg, selected_only=True)
        active_label = next((m["label"] for m in models if m["id"] == active_default), active_default)
        if added_count > 0:
            if mode == "single" or (added_count == 1 and switch_to_id):
                msg = t("models_adapted_single", self._lang, label=added_labels[0] if added_labels else active_label)
            else:
                msg = t("models_adapted_batch", self._lang, count=added_count)
        else:
            msg = t("models_switched", self._lang, label=active_label)

        self.popup._run_js("onScannedModelsApplied", {
            "ok": True,
            "added_count": added_count,
            "models": models,
            "default_model": active_default,
            "message": msg,
        })

    def _on_remove_model(self, model_id: str) -> None:
        """从配置中移除不再使用的已配置模型，原子保存并立即刷新模型列表。"""
        from i18n import t
        from providers import remove_configured_model

        candidate = json.loads(json.dumps(self.cfg))
        found, removed_label, remaining, new_default = remove_configured_model(candidate, model_id)
        if not found:
            self.popup._run_js("onModelRemoved", {
                "ok": False,
                "error": t("model_remove_not_found", self._lang),
            })
            return

        try:
            save_config_atomic(self.config_path, candidate)
        except OSError as exc:
            self.popup._run_js("onModelRemoved", {"ok": False, "error": str(exc)})
            return

        self.cfg.clear()
        self.cfg.update(candidate)
        self.popup._run_js("onModelRemoved", {
            "ok": True,
            "removed_id": model_id,
            "models": remaining,
            "default_model": new_default,
            "message": t("model_removed", self._lang, label=removed_label),
        })

    def _on_auto_start_changed(self, enabled: bool) -> None:
        from i18n import t
        from platform_utils import get_app_launch_command, is_auto_start_enabled, set_auto_start_enabled

        cmd = get_app_launch_command(BASE_DIR, config_path=self.config_path) if enabled else ""
        ok, err = set_auto_start_enabled(bool(enabled), command=cmd)
        actual = is_auto_start_enabled() if ok else not bool(enabled)
        msg = (
            t("autostart_on" if actual else "autostart_off", self._lang)
            if ok
            else t("autostart_failed", self._lang, err=err)
        )
        self.popup._run_js("onAutoStartUpdated", {
            "ok": ok,
            "enabled": actual,
            "message": msg,
        })

    def _begin_shutdown(self, restart=None):
        if self._exiting:
            return
        self._exiting = True
        if getattr(self, "_plan_cancel", None):
            self._plan_cancel.set()
        self._stop_worker()
        for worker in list(self._retiring_workers):
            worker.cancel()
        self._release_system_resources()

        from providers import shutdown_agy_session
        from codex_session import POOL

        def stop_clients():
            POOL.shutdown()
            shutdown_agy_session()

        shutdown = threading.Thread(target=stop_clients, name="QuickAsk-clients-shutdown", daemon=True)
        shutdown.start()

        def finish():
            # Keep Qt dispatching finished signals and retain each owner until its workers stop.
            workers = [*self._retiring_workers, *self.popup._async_workers, self.popup._update_dl_worker]
            if self._refboard:
                workers.extend(self._refboard._web_fetch_workers)
            if self.video_pin:
                workers.append(self.video_pin.player)
            if shutdown.is_alive() or any(w is not None and w.isRunning() for w in workers):
                QTimer.singleShot(50, finish)
                return
            if self.video_pin and self.video_pin.player:
                self.video_pin.release()
            if restart:
                restart()
            self.qt_app.quit()

        QTimer.singleShot(0, finish)

    def _release_system_resources(self) -> None:
        if os.name == "nt":
            if getattr(self, "video_pin", None):
                self.video_pin.stop()
            if getattr(self, "_hk_filter", None) is not None:
                try:
                    self.qt_app.removeNativeEventFilter(self._hk_filter)
                except Exception:
                    pass
                self._hk_filter = None
            user32 = ctypes.windll.user32
            for hk_id in list(self._registered_ids):
                user32.UnregisterHotKey(None, hk_id)
            self._registered_ids.clear()
            self._registered_combos.clear()
            self._paused_hotkey_combos = None
        else:
            mgr = getattr(self, "_pynput_hk_manager", None)
            if mgr is not None:
                mgr.stop()
                self._pynput_hk_manager = None
            self._registered_ids.clear()
            self._registered_combos.clear()
            self._paused_hotkey_combos = None
            self._paused_posix_specs = None
        if self.ipc_server is not None:
            try:
                self.ipc_server.close()
            except Exception:
                pass
            QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
            self.ipc_server = None
        if getattr(self, "overlay", None) is not None:
            try:
                self.overlay.close()
            except Exception:
                pass
        if getattr(self, "popup", None) is not None:
            try:
                self.popup.close()
            except Exception:
                pass
        if getattr(self, "_refboard", None) is not None:
            try:
                self._refboard.flush_autosave()
                self._refboard.close()
            except Exception:
                pass
        if getattr(self, "_pin_manager", None) is not None:
            try:
                self._pin_manager.close_all()
            except Exception:
                pass
        if hasattr(self, "tray_menu"):
            try:
                self.tray_menu.hide()
                self.tray_menu.close()
            except Exception:
                pass
        if hasattr(self, "tray"):
            self.tray.hide()

    def build_restart_command(self) -> list[str]:
        """构建安全重启命令行：兼容 PyInstaller 打包后的 .exe 与源码脚本入口。"""
        if getattr(sys, "frozen", False):
            return [sys.executable, "--config", str(self.config_path), "--demo"]
        entry_script = Path(sys.argv[0]).resolve()
        if not entry_script.exists():
            entry_script = BASE_DIR / "app.py"
        return [sys.executable, str(entry_script), "--config", str(self.config_path), "--demo"]

    def restart_app(self) -> None:
        """先释放全局热键与单实例锁，再拉起独立新进程并退出当前实例。"""
        cmd = self.build_restart_command()
        self.popup.hide_popup()
        self._begin_shutdown(lambda: self._launch_restart(cmd))

    @staticmethod
    def _launch_restart(cmd):
        import subprocess

        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(cmd, cwd=str(BASE_DIR), creationflags=flags)

    def _on_tray_activated(self, reason) -> None:
        import time

        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            now = time.monotonic()
            # 240ms 防抖：兼容手快双击触发，同时避免连续两次切换把刚弹出的窗口又藏掉
            if now - self._last_tray_toggle_at < 0.24:
                return
            self._last_tray_toggle_at = now
            if hasattr(self, "tray_menu") and self.tray_menu.isVisible():
                self.tray_menu.hide()
            from platform_utils import is_foreground_taskbar_native

            just_lost_to_taskbar = (
                self.popup.isVisible()
                and not self.popup.isMinimized()
                and is_foreground_taskbar_native()
                and (now - getattr(self.popup, "_last_deactivated_at", 0.0)) < 0.35
            )
            if self.popup.is_truly_foreground() or just_lost_to_taskbar:
                self.popup.hide_popup()
            elif self.popup.isVisible():
                self.popup.bring_to_front_native()
            else:
                self.popup.open_with_context(
                    source_label="托盘呼出",
                    reset_chat=False,
                    center_screen=True,
                )
        elif reason == QSystemTrayIcon.ActivationReason.Context:
            if hasattr(self, "tray_menu"):
                self.tray_menu.popup_at(QCursor.pos())

    def _open_screenshot_dir(self) -> None:
        from i18n import t
        from platform_utils import open_path_in_shell

        try:
            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            open_path_in_shell(self.screenshot_dir)
        except OSError as exc:
            self.popup.set_status(t("open_dir_failed", self._lang, err=exc))

    def quit(self) -> None:
        self._begin_shutdown()


def _configure_webengine_chromium_flags() -> None:
    """保留启动钩子以兼容调用方；Windows 11 主弹窗改用非透明 DWM 原生圆角窗口，不再叠加 Chromium 渲染覆盖参数。"""
    return


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="QuickAsk — Minimalist desktop AI floating assistant")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="配置文件路径")
    parser.add_argument("--demo", action="store_true", help="启动后立即弹出浮窗（默认双击也立即弹出）")
    parser.add_argument("--silent", action="store_true", help="静默启动至系统托盘（用于开机自动启动）")
    args = parser.parse_args(argv)

    from capture import enable_per_monitor_dpi_awareness

    enable_per_monitor_dpi_awareness()
    _configure_webengine_chromium_flags()
    if hasattr(QGuiApplication, "setHighDpiScaleFactorRoundingPolicy"):
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

    qt_app = QApplication(sys.argv)
    qt_app.setQuitOnLastWindowClosed(False)

    cfg_path = Path(args.config).resolve()
    is_default_cfg = os.path.normcase(str(cfg_path)) == os.path.normcase(str(DEFAULT_CONFIG_PATH.resolve()))
    legacy_candidates = [BASE_DIR / "config.json"] if is_default_cfg else None
    cfg, startup_notice = load_or_recover_config(
        cfg_path,
        interactive=True,
        legacy_candidates=legacy_candidates,
    )
    if cfg is None:
        return 1

    # 单实例互斥：若已有 QuickAsk 在运行，发送唤醒指令及目标配置路径并退出，避免重复建托盘图标
    probe = QLocalSocket()
    probe.connectToServer(SINGLE_INSTANCE_KEY)
    if probe.waitForConnected(220):
        ipc_msg = json.dumps({"action": "SHOW", "config_path": str(cfg_path)}, ensure_ascii=False).encode("utf-8")
        probe.write(ipc_msg)
        probe.flush()
        probe.waitForBytesWritten(220)
        probe.disconnectFromServer()
        return 0

    QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
    ipc_server = QLocalServer(qt_app)
    if not ipc_server.listen(SINGLE_INSTANCE_KEY):
        ipc_server.close()
        ipc_server = None

    controller = QuickAskApp(cfg, qt_app, config_path=cfg_path, ipc_server=ipc_server)

    def _on_ipc_connection() -> None:
        from i18n import t

        if ipc_server is None:
            return
        incoming_cfg = ""
        handled_any = False
        while ipc_server.hasPendingConnections():
            conn = ipc_server.nextPendingConnection()
            if conn is None:
                continue
            handled_any = True
            try:
                if conn.bytesAvailable() == 0:
                    conn.waitForReadyRead(120)
                raw_bytes = bytes(conn.readAll())
                conn.disconnectFromServer()
                try:
                    parsed = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
                    if isinstance(parsed, dict):
                        val = str(parsed.get("config_path") or "").strip()
                        if val:
                            incoming_cfg = val
                except Exception:
                    pass
            finally:
                conn.deleteLater()
        if not handled_any:
            return
        # 若正在截屏框选中，不强行弹出主窗打断当前截屏
        if controller.overlay.isVisible():
            return
        controller.popup.open_with_context(source_label="桌面", reset_chat=False)
        if incoming_cfg:
            try:
                inc_norm = os.path.normcase(str(Path(incoming_cfg).resolve()))
                cur_norm = os.path.normcase(str(controller.config_path.resolve()))
                if inc_norm != cur_norm:
                    msg = t("ipc_config_mismatch", controller._lang, current=str(controller.config_path))
                    QTimer.singleShot(260, lambda m=msg: controller.popup.set_status(m))
            except OSError:
                pass

    if ipc_server is not None:
        ipc_server.newConnection.connect(_on_ipc_connection)
    if startup_notice:
        QTimer.singleShot(450, lambda: controller.popup.set_status(startup_notice))
    if args.silent and not args.demo:
        from i18n import t

        controller.tray.showMessage(
            t("tray_ready_title", controller._lang),
            t(
                "tray_ready_body",
                controller._lang,
                smart=cfg["hotkeys"]["smart_ask"],
                region=cfg["hotkeys"]["region_capture"],
            ),
            QSystemTrayIcon.MessageIcon.Information,
            2800,
        )
    else:
        # 用户手动双击图标启动时直接弹出浮窗，避免误以为“双击没反应”
        QTimer.singleShot(
            180,
            lambda: controller.popup.open_with_context(
                source_label="桌面",
                selected_text="",
                reset_chat=True,
            ),
        )

    return qt_app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
