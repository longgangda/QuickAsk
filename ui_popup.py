# -*- coding: utf-8 -*-
"""
QuickAsk 现代 WebView 悬浮窗壳：
- PyQt5 无边框透明窗 + QWebEngineView 60fps 硬件渲染 + QWebChannel 双向桥接；
- 非阻塞高频异步顶栏拖动（拖窗期间保持 Chromium 60fps 动效持续运行，不触发 Win32 模态阻塞）；
- 截图 Base64 安全缩略图与高清大图预览；
- 保留纯 Python 侧状态接口，供 app.py 及后续 agy_backend.py 直接调用。
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import QBuffer, QEvent, QIODevice, QObject, QPoint, QRectF, Qt, QThread, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QCursor, QDesktopServices, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QMenu, QVBoxLayout, QWidget

from ui_corners import nested_radius, smooth_rect


BASE_DIR = Path(__file__).resolve().parent
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", BASE_DIR))
WEB_INDEX_PATH = RESOURCE_ROOT / "web" / "index.html"

VK_LBUTTON = 0x01
DRAG_TICK_MS = 8
DEFAULT_SHADOW_PAD = 10
MIN_PANEL_W = 340
MIN_PANEL_H = 210


def compute_resize_size(
    win_size: Tuple[int, int],
    cursor_origin: Tuple[int, int],
    cursor_now: Tuple[int, int],
    min_size: Tuple[int, int] = (MIN_PANEL_W, MIN_PANEL_H),
    max_size: Tuple[int, int] = (1400, 960),
) -> Tuple[int, int]:
    """根据起拖尺寸与光标位移计算安全钳位后的目标逻辑宽高。"""
    raw_w = int(win_size[0]) + (int(cursor_now[0]) - int(cursor_origin[0]))
    raw_h = int(win_size[1]) + (int(cursor_now[1]) - int(cursor_origin[1]))
    w = max(int(min_size[0]), min(int(max_size[0]), raw_w))
    h = max(int(min_size[1]), min(int(max_size[1]), raw_h))
    return w, h


class _ResizePreviewOverlay(QWidget):
    """纯 Qt 抗锯齿实时缩放轮廓预览层（~1.3ms/帧 120fps+ 跟手，彻底消除透明 WebEngine 拖拽缩放卡顿）。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.shadow_pad = DEFAULT_SHADOW_PAD
        self._accent = QColor("#38BDF8")
        self._is_light = False
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def configure_style(self, accent_hex: str, is_light: bool) -> None:
        col = QColor(accent_hex or "#38BDF8")
        self._accent = col if col.isValid() else QColor("#38BDF8")
        self._is_light = bool(is_light)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pad = float(self.shadow_pad)
        rect = QRectF(pad, pad, max(20.0, self.width() - pad * 2), max(20.0, self.height() - pad * 2))
        radius = 16.0

        # 1. 轻盈半透明玻璃轮廓填充 + 主题强调色细边
        fill = QColor(self._accent)
        fill.setAlpha(20 if self._is_light else 24)
        border = QColor(self._accent)
        border.setAlpha(178 if self._is_light else 196)
        path = smooth_rect(rect, radius)
        p.fillPath(path, fill)
        p.setPen(QPen(border, 1.5))
        p.drawPath(smooth_rect(rect.adjusted(0.75, 0.75, -0.75, -0.75), radius - 0.75))

        # 与网页缩放抓手一致，外缘向内 5px，仅显示右下角。
        p.save()
        p.setClipRect(QRectF(rect.right() - radius, rect.bottom() - radius, radius, radius))
        p.setPen(QPen(self._accent, 1.6))
        inset = 5.0 + 0.8
        p.drawPath(smooth_rect(rect.adjusted(inset, inset, -inset, -inset), radius - inset))
        p.restore()

        # 3. 右下角内侧极简实时像素尺寸微胶囊（视觉随光标走，零视线跳跃）
        card_w = max(0, int(round(rect.width())))
        card_h = max(0, int(round(rect.height())))
        label = f"{card_w} × {card_h}"
        font = QFont("Consolas", 9)
        font.setStyleHint(QFont.StyleHint.Monospace)
        p.setFont(font)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(label)
        th = fm.height()
        pw = tw + 16.0
        ph = th + 8.0
        pill_rect = QRectF(rect.right() - pw - 14.0, rect.bottom() - ph - 14.0, pw, ph)
        if pill_rect.left() > rect.left() + 8.0 and pill_rect.top() > rect.top() + 8.0:
            pill_bg = QColor(248, 250, 252, 232) if self._is_light else QColor(18, 21, 28, 228)
            pill_bd = QColor(15, 23, 42, 36) if self._is_light else QColor(255, 255, 255, 36)
            pill_fg = QColor(20, 23, 31) if self._is_light else QColor(236, 238, 242)
            pill_path = QPainterPath()
            pill_path.addRoundedRect(pill_rect, ph * 0.5, ph * 0.5)
            p.fillPath(pill_path, pill_bg)
            p.setPen(QPen(pill_bd, 1.0))
            p.drawPath(pill_path)
            p.setPen(pill_fg)
            p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, label)


class _AsyncCallWorker(QThread):
    """通用轻量后台任务线程：将网络健康评估与本地模型扫描移出 Qt 主 UI 线程，彻底消除冷启动与点击卡顿。"""

    completed = pyqtSignal(object)

    def __init__(self, fn: Callable[[], Any], parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception:
            result = None
        self.completed.emit(result)


class _UpdateDownloadWorker(QThread):
    """后台流式下载、校验并启动 Windows 静默更新脚本，实时汇报下载进度。"""

    progress = pyqtSignal(int, int, int)
    finished_result = pyqtSignal(dict)

    def __init__(
        self,
        download_url: str,
        asset_name: str,
        proxy_url: str,
        install_dir: Path,
        lang: str = "zh",
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._download_url = download_url
        self._asset_name = asset_name
        self._proxy_url = proxy_url
        self._install_dir = install_dir
        self._lang = lang

    def run(self) -> None:
        from updater import download_and_stage_update, launch_windows_self_update

        en = self._lang == "en"
        try:
            staging_dir, work_root = download_and_stage_update(
                self._download_url,
                self._asset_name,
                proxy_url=self._proxy_url,
                progress_cb=lambda pct, dl, total: self.progress.emit(int(pct), int(dl), int(total)),
            )
            if self.isInterruptionRequested():
                return
            launch_windows_self_update(
                staging_dir=staging_dir,
                install_dir=self._install_dir,
                cleanup_dir=work_root,
                exe_name=Path(sys.executable).name if getattr(sys, "frozen", False) else "QuickAsk.exe",
            )
            self.finished_result.emit({
                "ok": True,
                "restarting": True,
                "message": "Update ready, restarting QuickAsk…" if en else "更新包已就绪，正在自动替换并重启…",
            })
        except Exception as exc:
            self.finished_result.emit({
                "ok": False,
                "restarting": False,
                "error": (f"Update failed: {exc}" if en else f"自动更新失败：{exc}"),
            })


class _PopupMenu(QMenu):
    """自绘菜单轮廓和选中底色，文字、勾选标记和键盘交互仍由 QMenu 处理。"""

    def __init__(self, parent: QWidget, is_light: bool) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._bg = QColor("#FFFFFF" if is_light else "#1A1C23")
        self._border = QColor(15, 23, 42, 36) if is_light else QColor(255, 255, 255, 31)
        self._highlight = QColor(15, 23, 42, 18) if is_light else QColor(255, 255, 255, 23)
        fg = "#14171F" if is_light else "#ECEEF2"
        disabled = "rgba(15,23,42,0.35)" if is_light else "rgba(255,255,255,0.32)"
        self.setStyleSheet(
            "QMenu { background:transparent; border:1px solid transparent; padding:4px;"
            " font-family:'Segoe UI','Microsoft YaHei UI'; font-size:12px;"
            f" color:{fg}; }}"
            "QMenu::item { padding:5px 16px; background:transparent; }"
            f"QMenu::item:selected {{ color:{fg}; background:transparent; }}"
            f"QMenu::item:disabled {{ color:{disabled}; }}"
        )

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius = 8.0
        p.setBrush(self._bg)
        p.setPen(QPen(self._border, 1.0))
        p.drawPath(smooth_rect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5))
        action = self.activeAction()
        if action and action.isEnabled() and not action.isSeparator():
            row = QRectF(self.actionGeometry(action))
            p.fillPath(smooth_rect(row, nested_radius(radius, row.left())), self._highlight)
        p.end()
        super().paintEvent(event)


class _QuickAskWebView(QWebEngineView):
    """定制精简右键菜单的 QWebEngineView：保留编辑所需复制/剪切/粘贴/全选，隐藏开发者菜单。"""

    def __init__(self, popup: "QuickAskPopup") -> None:
        super().__init__(popup)
        self._popup = popup

    def create_popup_menu(self) -> QMenu:
        is_light = (self._popup.cfg.get("ui") or {}).get("theme") == "light"
        return _PopupMenu(self, is_light)

    def contextMenuEvent(self, event) -> None:
        from i18n import resolve_lang

        en = resolve_lang(self._popup.cfg) == "en"
        page = self.page()
        menu = self.create_popup_menu()
        try:
            actions_spec = (
                (QWebEnginePage.WebAction.Cut, "Cut" if en else "剪切"),
                (QWebEnginePage.WebAction.Copy, "Copy" if en else "复制"),
                (QWebEnginePage.WebAction.Paste, "Paste" if en else "粘贴"),
                (QWebEnginePage.WebAction.SelectAll, "Select All" if en else "全选"),
            )
            added = 0
            for web_act, label in actions_spec:
                act = page.action(web_act)
                if act is not None and act.isEnabled():
                    item = menu.addAction(label)
                    item.triggered.connect(act.trigger)
                    added += 1
            if added > 0:
                menu.exec(event.globalPos())
        finally:
            menu.deleteLater()


def is_left_mouse_button_down() -> bool:
    """检测逻辑主鼠标按键（兼容 Windows 交换左右键）是否处于物理按下态，用于非阻塞拖窗自动识别松手。"""
    if os.name != "nt":
        return False
    from platform_utils import is_primary_mouse_button_down

    return is_primary_mouse_button_down()


def compute_drag_position(
    win_origin: Tuple[int, int],
    cursor_origin: Tuple[int, int],
    cursor_now: Tuple[int, int],
) -> Tuple[int, int]:
    """根据起拖瞬间窗口/光标全局坐标与当前光标坐标，计算目标窗口左上角位置。"""
    return (
        win_origin[0] + (cursor_now[0] - cursor_origin[0]),
        win_origin[1] + (cursor_now[1] - cursor_origin[1]),
    )


def clamp_panel_to_screen(
    win_size: Tuple[int, int],
    avail_size: Tuple[int, int],
    margin: int = 12,
    min_size: Tuple[int, int] = (MIN_PANEL_W, MIN_PANEL_H),
) -> Tuple[int, int]:
    """将浮窗逻辑宽高安全夹紧在当前屏幕可用区内，防止跨小屏或 150%/200% 高缩放时越界裁切。"""
    aw = max(1, int(avail_size[0]))
    ah = max(1, int(avail_size[1]))
    safe_max_w = max(1, aw - max(0, int(margin)))
    safe_max_h = max(1, ah - max(0, int(margin)))
    eff_min_w = min(int(min_size[0]), safe_max_w)
    eff_min_h = min(int(min_size[1]), safe_max_h)
    w = max(eff_min_w, min(int(win_size[0]), safe_max_w))
    h = max(eff_min_h, min(int(win_size[1]), safe_max_h))
    return w, h


def compute_panel_geometry(
    screen_w: int,
    screen_h: int,
    width_ratio: float = 0.5,
    height_ratio: float = 0.5,
    shadow_pad: int = DEFAULT_SHADOW_PAD,
) -> Tuple[int, int]:
    """根据当前屏幕逻辑宽高与比例，计算包含透明阴影留边的浮窗逻辑尺寸。"""
    if screen_w <= 0 or screen_h <= 0:
        raise ValueError(f"无效屏幕尺寸: {screen_w}x{screen_h}")
    if not (0.1 <= width_ratio <= 1.0 and 0.1 <= height_ratio <= 1.0):
        raise ValueError(f"无效窗口比例: {width_ratio}, {height_ratio}")
    panel_w = max(340, round(screen_w * width_ratio))
    panel_h = max(210, round(screen_h * height_ratio))
    pad = max(0, int(shadow_pad)) * 2
    return panel_w + pad, panel_h + pad


def encode_thumbnail_data_url(image_path: str, max_w: int = 260, max_h: int = 168) -> Tuple[str, str]:
    """将本地 PNG 截图编码为缩略图 data URL，返回 (data_url, 'W × H')。"""
    p = Path(image_path)
    if not p.exists():
        return "", ""
    pix = QPixmap(str(p))
    if pix.isNull():
        return "", ""
    dim = f"{pix.width()} × {pix.height()}"
    thumb = pix.scaled(max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    thumb.save(buf, "PNG")
    b64 = base64.b64encode(bytes(buf.data())).decode("ascii")
    return f"data:image/png;base64,{b64}", dim


class ImagePreviewDialog(QDialog):
    """点击缩略图弹出的极简暗黑高清大图查看器（自动适配当前屏幕 DPI 与可用高度）。"""

    def __init__(self, image_path: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        # 仅依据父窗当前实时置顶状态（_pinned 或临时置顶），不读可能过期的 Qt WindowFlags
        if parent is not None and (
            getattr(parent, "_pinned", False)
            or getattr(parent, "is_temporarily_topmost", False)
        ):
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setWindowTitle(Path(image_path).name)
        parent_cfg = getattr(parent, "cfg", None) if parent is not None else None
        is_light = isinstance(parent_cfg, dict) and (parent_cfg.get("ui") or {}).get("theme") == "light"
        if is_light:
            self.setStyleSheet("background:#F8FAFC; color:#14171F;")
        else:
            self.setStyleSheet("background:#09090B; color:#F4F4F6;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        lbl = QLabel()
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        anchor_pt = parent.frameGeometry().center() if parent is not None else QCursor.pos()
        screen = QGuiApplication.screenAt(anchor_pt) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        if avail is not None:
            max_w = max(320, min(1040, int(avail.width() * 0.82) - 28))
            max_h = max(220, min(740, int(avail.height() * 0.82) - 28))
        else:
            max_w, max_h = 1040, 740

        pix = QPixmap(image_path)
        if not pix.isNull():
            if pix.width() > max_w or pix.height() > max_h:
                pix = pix.scaled(max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            lbl.setPixmap(pix)
        layout.addWidget(lbl)
        dlg_w = min(max_w + 28, max(320, pix.width() + 28))
        dlg_h = min(max_h + 28, max(220, pix.height() + 28))
        self.resize(dlg_w, dlg_h)
        if avail is not None:
            cx = avail.left() + max(0, (avail.width() - dlg_w) // 2)
            cy = avail.top() + max(0, (avail.height() - dlg_h) // 2)
            self.move(cx, cy)


class _PopupBridge(QObject):
    """暴露给前端 index.html 的 QWebChannel 桥接对象。"""

    def __init__(self, popup: "QuickAskPopup") -> None:
        super().__init__(popup)
        self._popup = popup

    @pyqtSlot(str)
    def openSource(self, url: str) -> None:
        from providers import valid_source_url
        target = QUrl(url, QUrl.ParsingMode.StrictMode)
        if valid_source_url(url) and target.isValid() and target.host() and not target.userInfo():
            QDesktopServices.openUrl(target)

    @pyqtSlot(str, bool)
    def requestUsage(self, model_id: str, force: bool) -> None:
        self._popup.request_usage(model_id, force)

    @pyqtSlot()
    def onReady(self) -> None:
        self._popup._on_web_ready()

    @pyqtSlot(str)
    def sendPrompt(self, payload_json: str) -> None:
        try:
            payload = json.loads(payload_json)
        except Exception:
            return
        self._popup.send_requested.emit(payload)

    @pyqtSlot(str)
    def compactConversation(self, payload_json: str) -> None:
        try:
            payload = json.loads(payload_json)
        except ValueError:
            return
        if isinstance(payload, dict):
            self._popup.compact_requested.emit(payload)

    @pyqtSlot()
    def stopGeneration(self) -> None:
        self._popup._stop_demo()
        self._popup.stop_requested.emit()

    @pyqtSlot()
    def recapture(self) -> None:
        self._popup.recapture_requested.emit()

    @pyqtSlot(str)
    def handoff(self, payload_json: str) -> None:
        try:
            payload = json.loads(payload_json)
        except Exception:
            payload = {}
        self._popup.handoff_requested.emit(payload)

    @pyqtSlot()
    def closePopup(self) -> None:
        self._popup.hide_popup()

    @pyqtSlot(bool)
    def togglePin(self, pinned: bool) -> None:
        self._popup.set_pinned(bool(pinned), emit_change=True)

    @pyqtSlot(str)
    def setTheme(self, theme: str) -> None:
        mode = "light" if theme == "light" else "dark"
        self._popup._sync_native_surface_theme(mode)
        self._popup.theme_changed.emit(mode)

    @pyqtSlot(int)
    def setWindowOpacity(self, opacity_pct: int) -> None:
        self._popup._sync_native_window_opacity(opacity_pct)

    @pyqtSlot(str)
    def copyText(self, text: str) -> None:
        app = QApplication.instance()
        if app is not None:
            app.clipboard().setText(text)

    @pyqtSlot(str)
    def openImagePreview(self, image_path: str) -> None:
        if image_path and Path(image_path).exists():
            dlg = ImagePreviewDialog(image_path, self._popup)
            dlg.exec()

    @pyqtSlot()
    def startWindowDrag(self) -> None:
        self._popup.start_window_drag()

    @pyqtSlot()
    def endWindowDrag(self) -> None:
        self._popup.stop_window_drag()

    @pyqtSlot()
    def startWindowResize(self) -> None:
        self._popup.start_window_resize()

    @pyqtSlot()
    def endWindowResize(self) -> None:
        self._popup.stop_window_resize()

    @pyqtSlot(bool)
    def setHotkeyRecording(self, active: bool) -> None:
        self._popup.hotkey_recording_changed.emit(bool(active))

    @pyqtSlot()
    def openConfig(self) -> None:
        self._popup.open_config_requested.emit()

    @pyqtSlot()
    def openConfigDir(self) -> None:
        self._popup.open_config_dir_requested.emit()

    @pyqtSlot()
    def openMemory(self) -> None:
        self._popup.open_memory_requested.emit()

    @pyqtSlot(str)
    def setDefaultModel(self, model_id: str) -> None:
        mid = str(model_id or "").strip()
        if mid:
            self._popup.default_model_changed.emit(mid)

    @pyqtSlot(str)
    def testProviderConnection(self, payload_json: str) -> None:
        try:
            data = json.loads(payload_json)
        except Exception:
            return
        self._popup.test_provider_async(data)

    @pyqtSlot(str)
    def saveSession(self, payload_json: str) -> None:
        try:
            data = json.loads(payload_json)
        except Exception:
            return
        if isinstance(data, dict):
            self._popup.save_session_requested.emit(data)

    @pyqtSlot(str)
    def listSessions(self, query: str) -> None:
        self._popup.list_sessions_requested.emit(str(query or ""))

    @pyqtSlot(str)
    def loadSession(self, session_id: str) -> None:
        sid = str(session_id or "").strip()
        if sid:
            self._popup.load_session_requested.emit(sid)

    @pyqtSlot(str)
    def deleteSession(self, session_id: str) -> None:
        sid = str(session_id or "").strip()
        if sid:
            self._popup.delete_session_requested.emit(sid)

    @pyqtSlot()
    def clearSessions(self) -> None:
        self._popup.clear_sessions_requested.emit()

    @pyqtSlot(str)
    def saveSettings(self, payload_json: str) -> None:
        try:
            data = json.loads(payload_json)
        except Exception:
            return
        self._popup.save_settings_requested.emit(data)

    @pyqtSlot(str)
    def quickAddProvider(self, payload_json: str) -> None:
        try:
            data = json.loads(payload_json)
        except Exception:
            return
        self._popup.quick_add_provider_requested.emit(data)

    @pyqtSlot(str)
    def applyScannedModels(self, payload_json: str) -> None:
        try:
            data = json.loads(payload_json)
        except Exception:
            return
        self._popup.apply_scanned_models_requested.emit(data)

    @pyqtSlot(str)
    def removeModel(self, model_id: str) -> None:
        mid = str(model_id or "").strip()
        if mid:
            self._popup.remove_model_requested.emit(mid)

    @pyqtSlot(bool)
    def setAutoStart(self, enabled: bool) -> None:
        self._popup.auto_start_changed.emit(bool(enabled))

    @pyqtSlot(int, int)
    def setOceanCounts(self, shark_count: int, fish_count: int) -> None:
        s = max(0, min(5, int(shark_count)))
        f = max(0, min(80, int(fish_count)))
        self._popup.ocean_counts_changed.emit(s, f)

    @pyqtSlot(str, str)
    def setBackgroundScene(self, scene: str, params_json: str) -> None:
        sc = str(scene or "ocean").strip().lower()
        raw_params = str(params_json or "{}").strip() or "{}"
        self._popup.bg_scene_changed.emit(sc, raw_params)

    @pyqtSlot()
    def pickScreenshotDir(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        from i18n import resolve_lang, t
        lang = resolve_lang(self._popup.cfg)
        cur = str(Path(self._popup.cfg.get("capture", {}).get("screenshot_dir", "")).expanduser())
        chosen = QFileDialog.getExistingDirectory(self._popup, t("pick_dir_title", lang), cur)
        if chosen:
            self._popup._run_js("onScreenshotDirPicked", chosen)

    @pyqtSlot(str)
    def chatGPTPlan(self, action: str) -> None:
        self._popup.chatgpt_plan_requested.emit(action)

    @pyqtSlot()
    def scanModels(self) -> None:
        self._popup.scan_models_async()

    @pyqtSlot()
    def checkNetwork(self) -> None:
        self._popup.check_network_async(show_toast=True)

    @pyqtSlot()
    def pickLocalFiles(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        from i18n import resolve_lang, t
        lang = resolve_lang(self._popup.cfg)
        paths, _ = QFileDialog.getOpenFileNames(
            self._popup,
            t("pick_files_title", lang),
            "",
            t("pick_files_filter", lang),
        )
        if paths:
            self._popup.attach_local_files(paths)

    @pyqtSlot()
    def pasteClipboardImage(self) -> None:
        self._popup.attach_clipboard_image()

    @pyqtSlot(str, str, str)
    def testHotkey(self, spec: str, role: str, other_spec: str) -> None:
        res = self._popup.probe_hotkey(spec, role, other_spec)
        self._popup._run_js("onHotkeyTested", res)

    @pyqtSlot(bool)
    def setAgentMode(self, enabled: bool) -> None:
        self._popup.agent_mode_changed.emit(bool(enabled))

    @pyqtSlot(int, int)
    def showWorkspaceMenu(self, x: int, y: int) -> None:
        self._popup.show_workspace_menu(QPoint(x, y))

    @pyqtSlot()
    def pickWorkspaceDir(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        from i18n import resolve_lang, t

        lang = resolve_lang(self._popup.cfg)
        cur_raw = str((self._popup.cfg.get("agent") or {}).get("workspace_dir") or "").strip()
        cur = str(Path(cur_raw).expanduser()) if cur_raw else str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self._popup, t("workspace_pick_title", lang), cur)
        if chosen:
            self._popup.workspace_dir_changed.emit(chosen)

    @pyqtSlot(str, bool)
    def approveToolCall(self, call_id: str, approved: bool) -> None:
        cid = str(call_id or "").strip()
        if cid:
            self._popup.tool_approval_decided.emit(cid, bool(approved))

    @pyqtSlot(str)
    def undoToolChange(self, call_id: str) -> None:
        cid = str(call_id or "").strip()
        if cid:
            self._popup.tool_undo_requested.emit(cid)

    @pyqtSlot(str, str)
    def submitQuestionAnswer(self, call_id: str, answer_json: str) -> None:
        cid = str(call_id or "").strip()
        if cid:
            self._popup.question_answered.emit(cid, str(answer_json or "{}"))

    @pyqtSlot(bool)
    def checkForUpdates(self, force: bool) -> None:
        self._popup.check_updates_async(force=bool(force))

    @pyqtSlot()
    def installAppUpdate(self) -> None:
        self._popup.start_update_install()

    @pyqtSlot(str)
    def openReleasePage(self, url: str) -> None:
        import webbrowser
        from updater import GITHUB_RELEASES_PAGE, is_trusted_download_url

        target = str(url or "").strip()
        if not is_trusted_download_url(target):
            target = GITHUB_RELEASES_PAGE
        try:
            webbrowser.open(target)
        except Exception:
            pass


class QuickAskPopup(QWidget):
    """基于 QWebEngineView 的 60fps 无边框圆角透明悬浮提问窗。"""

    send_requested = pyqtSignal(dict)
    compact_requested = pyqtSignal(dict)
    stop_requested = pyqtSignal()
    recapture_requested = pyqtSignal()
    handoff_requested = pyqtSignal(dict)
    open_config_requested = pyqtSignal()
    open_config_dir_requested = pyqtSignal()
    open_memory_requested = pyqtSignal()
    default_model_changed = pyqtSignal(str)
    save_session_requested = pyqtSignal(dict)
    list_sessions_requested = pyqtSignal(str)
    load_session_requested = pyqtSignal(str)
    delete_session_requested = pyqtSignal(str)
    clear_sessions_requested = pyqtSignal()
    save_settings_requested = pyqtSignal(dict)
    quick_add_provider_requested = pyqtSignal(dict)
    apply_scanned_models_requested = pyqtSignal(dict)
    chatgpt_plan_requested = pyqtSignal(str)
    remove_model_requested = pyqtSignal(str)
    theme_changed = pyqtSignal(str)
    pin_changed = pyqtSignal(bool)
    hotkey_recording_changed = pyqtSignal(bool)
    auto_start_changed = pyqtSignal(bool)
    ocean_counts_changed = pyqtSignal(int, int)
    bg_scene_changed = pyqtSignal(str, str)
    agent_mode_changed = pyqtSignal(bool)
    workspace_dir_changed = pyqtSignal(str)
    tool_approval_decided = pyqtSignal(str, bool)
    tool_undo_requested = pyqtSignal(str)
    question_answered = pyqtSignal(str, str)
    update_restart_requested = pyqtSignal()

    def __init__(
        self,
        cfg: Dict[str, Any],
        parent: Optional[QWidget] = None,
        config_path: Optional[Path] = None,
    ) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self._config_path = Path(config_path).resolve() if config_path else None
        self._pinned = bool((cfg.get("ui") or {}).get("pinned", False))
        self._temp_topmost = False
        self._temp_topmost_guard_until = 0.0
        self._owned_popup_seen = False
        self._topmost_ref_checker: Optional[Callable[[], bool]] = None
        self._temp_topmost_recheck_timer = QTimer(self)
        self._temp_topmost_recheck_timer.setSingleShot(True)
        self._temp_topmost_recheck_timer.timeout.connect(self._recheck_temp_topmost_on_deactivate)
        self._web_ready = False
        self._pending_opens: List[Dict[str, Any]] = []
        self._pending_settings_pane: Optional[str] = None
        self._hotkey_probe_cb: Optional[Callable[[str, str, str], Dict[str, Any]]] = None
        self._hotkey_conflicts: List[str] = []
        self._async_workers: List[_AsyncCallWorker] = []
        self._latest_update_info: Optional[Dict[str, Any]] = None
        self._update_dl_worker: Optional[_UpdateDownloadWorker] = None
        self._closing = False
        self._last_deactivated_at: float = 0.0
        self.usage_summary: Optional[Callable[[str], dict]] = None
        self._balance_cache: Dict[bytes, dict] = {}
        self._balance_pending: Dict[bytes, str] = {}
        self._active_balance_key = None
        self.hide_blocked: Callable[[], bool] = lambda: False
        self._hide_epoch = 0
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(lambda: self._request_safe_hide(automatic=True))
        self._user_resized = False
        self._screen_change_connected = False
        self._last_screen_dpr: float = 1.0

        # 非阻塞顶栏拖窗定时器（替代阻塞式 Win32 模态拖拽循环，拖动时保持 60fps 动效流畅）
        self._dragging = False
        self._drag_started_with_lbutton = False
        self._drag_win_origin: Tuple[int, int] = (0, 0)
        self._drag_cursor_origin: Tuple[int, int] = (0, 0)
        self._drag_timer = QTimer(self)
        self._drag_timer.setInterval(DRAG_TICK_MS)
        self._drag_timer.timeout.connect(self._on_drag_tick)

        # 非阻塞右下角缩放定时器（驱动纯 Qt 120fps+ 轮廓预览框，松手一次性精确缩放 WebEngine 杜绝卡顿）
        self._resizing = False
        self._resize_started_with_lbutton = False
        self._resize_win_size: Tuple[int, int] = (0, 0)
        self._resize_cursor_origin: Tuple[int, int] = (0, 0)
        self._resize_max_size: Tuple[int, int] = (1400, 960)
        self._resize_target_size: Tuple[int, int] = (0, 0)
        self._native_frame = self._use_native_opaque_frame()
        self._shadow_pad = 0 if self._native_frame else DEFAULT_SHADOW_PAD
        self._resize_overlay = _ResizePreviewOverlay(None)
        self._resize_overlay.shadow_pad = self._shadow_pad
        self._resize_timer = QTimer(self)
        self._resize_timer.setInterval(DRAG_TICK_MS)
        self._resize_timer.timeout.connect(self._on_resize_tick)

        # 首件演示用流式计时器（阶段 2 替换为真实 agy.exe 流式输出）
        self._demo_timer = QTimer(self)
        self._demo_timer.setInterval(16)
        self._demo_timer.timeout.connect(self._on_demo_tick)
        self._demo_buffer = ""
        self._demo_cursor = 0
        self._demo_phase_ticks = 0

        self._init_window()
        self._build_webview()

    def _calc_target_size(self, screen) -> Tuple[int, int]:
        ui_cfg = self.cfg.get("ui") if isinstance(self.cfg.get("ui"), dict) else {}
        try:
            w_ratio = float(ui_cfg.get("width_ratio", 0.5))
        except (TypeError, ValueError):
            w_ratio = 0.5
        try:
            h_ratio = float(ui_cfg.get("height_ratio", 0.5))
        except (TypeError, ValueError):
            h_ratio = 0.5
        if not (0.1 <= w_ratio <= 1.0):
            w_ratio = max(0.1, min(1.0, w_ratio)) if w_ratio == w_ratio else 0.5
        if not (0.1 <= h_ratio <= 1.0):
            h_ratio = max(0.1, min(1.0, h_ratio)) if h_ratio == h_ratio else 0.5
        if screen is not None:
            avail = screen.availableGeometry()
            sw, sh = avail.width(), avail.height()
            raw_size = compute_panel_geometry(sw, sh, w_ratio, h_ratio, self._shadow_pad)
            return clamp_panel_to_screen(raw_size, (sw, sh))
        return compute_panel_geometry(960, 600, w_ratio, h_ratio, self._shadow_pad)

    def _bind_screen_change_signal(self) -> None:
        if self._screen_change_connected:
            return
        wh = self.windowHandle()
        if wh is not None:
            wh.screenChanged.connect(self._on_screen_changed)
            self._screen_change_connected = True
            cur_scr = wh.screen()
            if cur_scr is not None:
                self._last_screen_dpr = float(cur_scr.devicePixelRatio() or 1.0)

    def _on_screen_changed(self, screen) -> None:
        """跨不同 DPI 缩放屏幕时同步重算前端 Canvas DPR，并在拖动或越界时安全重锚/夹紧窗口尺寸。"""
        if screen is None:
            return
        new_dpr = float(screen.devicePixelRatio() or 1.0)
        dpr_changed = abs(new_dpr - self._last_screen_dpr) > 0.01
        self._last_screen_dpr = new_dpr

        if self._dragging and dpr_changed:
            cur = QCursor.pos()
            self._drag_win_origin = (self.x(), self.y())
            self._drag_cursor_origin = (cur.x(), cur.y())

        avail = screen.availableGeometry()
        cw, ch = clamp_panel_to_screen((self.width(), self.height()), (avail.width(), avail.height()))
        if cw != self.width() or ch != self.height():
            self.resize(cw, ch)
        if dpr_changed:
            # 触发前端 Canvas 重算 DPR，防止异 DPI 跨屏后深海背景发虚或裁切
            QTimer.singleShot(40, lambda: self._run_js("onDisplayMetricsChanged"))
            QTimer.singleShot(140, lambda: self._run_js("onDisplayMetricsChanged"))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._native_frame:
            from platform_utils import apply_win11_round_corners_native

            apply_win11_round_corners_native(self)
        self._shown_once = True
        self._bind_screen_change_signal()
        if self._web_ready:
            QTimer.singleShot(30, lambda: self._run_js("onDisplayMetricsChanged"))
            self._run_js("refreshUsage")

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._hide_epoch += 1
        self._hide_timer.stop()
        self._clear_temp_topmost()
        self.hotkey_recording_changed.emit(False)

    def _is_widget_owned_by_self(self, w: Optional[QWidget]) -> bool:
        """判断给定 QWidget 是否为本主窗自身或其直接/间接子级弹出层（排除托盘菜单、画板/贴屏右键菜单等）。"""
        cur = w
        seen = set()
        for _ in range(12):
            if cur is None or id(cur) in seen:
                break
            seen.add(id(cur))
            if cur is self:
                return True
            parent_w = cur.parentWidget()
            if parent_w is None:
                p_obj = cur.parent()
                parent_w = p_obj if isinstance(p_obj, QWidget) else None
            cur = parent_w
        return False

    def _is_self_or_owned_active(self) -> bool:
        """判断当前焦点是否仍在主聊天窗自身、其自有模态/弹出菜单或 Win32 自有弹窗链中。"""
        if self.isActiveWindow():
            return True
        modal = QApplication.activeModalWidget()
        if modal is not None and self._is_widget_owned_by_self(modal):
            return True
        popup = QApplication.activePopupWidget()
        if popup is not None and self._is_widget_owned_by_self(popup):
            return True
        active_win = QApplication.activeWindow()
        if active_win is not None and self._is_widget_owned_by_self(active_win):
            return True
        from platform_utils import is_window_or_owned_foreground

        return is_window_or_owned_foreground(self)

    def _recheck_temp_topmost_on_deactivate(self) -> None:
        """失焦后复核：确认焦点离开本窗及自有弹窗后解除临时置顶；自有弹窗关闭瞬间给予 1 次交接宽限防误清。"""
        if not self._temp_topmost or self._pinned:
            self._owned_popup_seen = False
            return
        if self.isActiveWindow():
            self._owned_popup_seen = False
            return
        if not self._is_self_or_owned_active():
            if self._owned_popup_seen:
                # 刚从自有弹窗（如大图预览窗）关闭：给 Windows 一帧把焦点交回本窗后再复核
                self._owned_popup_seen = False
                self._temp_topmost_recheck_timer.start(80)
                return
            self._clear_temp_topmost()
            return
        # 仍有自有弹窗/对话框占焦时持续低频复核，确保关闭弹窗且焦点移去外部软件时能自动退回普通层级
        self._owned_popup_seen = True
        self._temp_topmost_recheck_timer.start(120)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() != QEvent.Type.ActivationChange:
            return
        self._hide_epoch += 1
        self._hide_timer.stop()
        if self.isActiveWindow():
            self._temp_topmost_recheck_timer.stop()
            self._owned_popup_seen = False
            # 置顶画板/贴屏并存时，用户直接用鼠标点击主窗激活也同步临时升至其上方（不重复抢焦）
            if not self._pinned and not self._temp_topmost and self._should_elevate_above_topmost(None):
                self._temp_topmost = True
                self._temp_topmost_guard_until = time.monotonic() + 0.12
                from platform_utils import set_window_topmost_native

                set_window_topmost_native(self, True)
            return
        self._last_deactivated_at = time.monotonic()
        if self._can_hide(automatic=True, initial=True):
            self._hide_timer.start(250)
        if not self._temp_topmost or self._pinned:
            return
        now = time.monotonic()
        if now < self._temp_topmost_guard_until:
            delay_ms = max(20, int((self._temp_topmost_guard_until - now) * 1000) + 25)
        else:
            # 延后 1 帧复核，避免本窗 -> 子对话框/菜单/WebEngine 焦点交接间隙误清临时置顶
            delay_ms = 16
        self._temp_topmost_recheck_timer.start(delay_ms)

    @staticmethod
    def _use_native_opaque_frame() -> bool:
        from platform_utils import is_windows11_native

        return (is_windows11_native() and QGuiApplication.platformName() == "windows"
                and os.environ.get("QUICKASK_TRANSLUCENT_POPUP") != "1")

    def _sync_native_surface_theme(self, mode: str) -> None:
        if self._native_frame:
            color = "#fcfcfe" if mode == "light" else "#101116"
            self.web.setStyleSheet(f"background: {color};")
            self.web.page().setBackgroundColor(QColor(color))

    def _sync_native_window_opacity(self, opacity_pct: int) -> None:
        if self._native_frame:
            self.setWindowOpacity(max(55, min(98, opacity_pct)) / 100.0)

    def _init_window(self) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self._pinned:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if self._native_frame:
            from providers import extract_appearance_settings

            self._sync_native_window_opacity(extract_appearance_settings(self.cfg)["opacity"])
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAcceptDrops(True)
        self.setMinimumSize(340, 210)
        win_w, win_h = self._calc_target_size(QGuiApplication.primaryScreen())
        self.resize(win_w, win_h)

    @property
    def is_temporarily_topmost(self) -> bool:
        return self._temp_topmost

    def set_topmost_ref_checker(self, checker: Optional[Callable[[], bool]]) -> None:
        """注册“是否存在可见置顶画板/贴屏”的回调，使所有唤起聊天窗入口都能自动浮在其上方。"""
        self._topmost_ref_checker = checker

    def _should_elevate_above_topmost(self, explicit: Optional[bool]) -> bool:
        if explicit is not None:
            return bool(explicit)
        if self._topmost_ref_checker is not None:
            try:
                return bool(self._topmost_ref_checker())
            except Exception:
                return False
        return False

    def is_truly_foreground(self) -> bool:
        """判断窗口是否不仅可见，而且确实处于系统最前焦点态（未被其他应用窗口遮挡）。"""
        if not self.isVisible() or self.isMinimized():
            return False
        if os.name == "nt":
            from platform_utils import get_foreground_hwnd_native, is_window_or_owned_foreground

            if get_foreground_hwnd_native():
                return is_window_or_owned_foreground(self)
        return self.isActiveWindow()

    def _clear_temp_topmost(self) -> None:
        """退出因压过置顶画板/贴屏而触发的临时置顶，无痕恢复用户原本的图钉状态。"""
        self._temp_topmost_recheck_timer.stop()
        self._owned_popup_seen = False
        if not self._temp_topmost:
            return
        self._temp_topmost = False
        self._temp_topmost_guard_until = 0.0
        if self._pinned:
            return
        from platform_utils import set_window_topmost_native

        if not set_window_topmost_native(self, False, allow_hidden=True):
            if bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint):
                was_visible = self.isVisible()
                self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
                if was_visible:
                    self.show()

    def bring_to_front_native(self, *, elevate_above_topmost: Optional[bool] = None) -> None:
        """毫秒级强制前置并激活焦点：穿透 Windows 11 托盘焦点拦截，并在需要时临时压过置顶画板/贴屏。"""
        should_elevate = self._should_elevate_above_topmost(elevate_above_topmost)
        self._temp_topmost_recheck_timer.stop()
        if should_elevate and not self._pinned:
            self._temp_topmost = True
            self._temp_topmost_guard_until = time.monotonic() + 0.35
        elif not should_elevate and not self._pinned and self._temp_topmost:
            self._clear_temp_topmost()
        effective_topmost = bool(self._pinned or self._temp_topmost)
        if self.isMinimized():
            self.setWindowState((self.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
        self.show()
        from platform_utils import bring_window_to_front_native

        if not bring_window_to_front_native(self, topmost=effective_topmost):
            self._apply_native_topmost(effective_topmost)
        self.raise_()
        self.activateWindow()
        self.web.setFocus()

    def _apply_native_topmost(self, pinned: bool) -> None:
        """同步窗口置顶状态：Windows 下优先用 SetWindowPos 无闪烁切换，其他平台回退 Qt flag。"""
        from platform_utils import set_window_topmost_native

        if set_window_topmost_native(self, pinned):
            return
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(pinned))
        if was_visible:
            self.show()
            self.raise_()
            self.activateWindow()

    def set_pinned(self, pinned: bool, emit_change: bool = False) -> None:
        new_val = bool(pinned)
        self._temp_topmost_recheck_timer.stop()
        self._temp_topmost = False
        self._temp_topmost_guard_until = 0.0
        self._pinned = new_val
        self._apply_native_topmost(new_val)
        if emit_change:
            self.pin_changed.emit(new_val)

    def _build_webview(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.web = _QuickAskWebView(self)
        if self._native_frame:
            self._sync_native_surface_theme(self.cfg["ui"].get("theme", "dark"))
        else:
            self.web.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.web.setStyleSheet("background: transparent;")
            self.web.page().setBackgroundColor(Qt.GlobalColor.transparent)
        self.web.setAcceptDrops(False)
        self.web.installEventFilter(self)

        settings = self.web.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True)
        if sys.platform == "darwin":
            ui_font, mono_font = "SF Pro Text", "Menlo"
        elif os.name != "nt":
            ui_font, mono_font = "DejaVu Sans", "DejaVu Sans Mono"
        else:
            ui_font, mono_font = "Segoe UI", "Cascadia Code"
        settings.setFontFamily(QWebEngineSettings.FontFamily.StandardFont, ui_font)
        settings.setFontFamily(QWebEngineSettings.FontFamily.SansSerifFont, ui_font)
        settings.setFontFamily(QWebEngineSettings.FontFamily.FixedFont, mono_font)

        self._bridge = _PopupBridge(self)
        self._channel = QWebChannel(self.web.page())
        self._channel.registerObject("bridge", self._bridge)
        self.web.page().setWebChannel(self._channel)

        if not WEB_INDEX_PATH.exists():
            raise FileNotFoundError(f"缺少前端界面文件: {WEB_INDEX_PATH}")
        self.web.load(QUrl.fromLocalFile(str(WEB_INDEX_PATH)))
        layout.addWidget(self.web)

    def set_hotkey_probe(self, cb: Callable[[str, str, str], Dict[str, Any]]) -> None:
        self._hotkey_probe_cb = cb

    def set_hotkey_conflicts(self, conflicts: List[str]) -> None:
        self._hotkey_conflicts = list(conflicts or [])

    def probe_hotkey(self, spec: str, role: str, other_spec: str = "") -> Dict[str, Any]:
        if self._hotkey_probe_cb is not None:
            return self._hotkey_probe_cb(spec, role, other_spec)
        return {"ok": True, "role": role, "normalized": spec, "error": ""}

    def _extract_dropped_local_paths(self, mime_data) -> List[str]:
        if mime_data is None or not mime_data.hasUrls():
            return []
        paths: List[str] = []
        for url in mime_data.urls():
            if url.isLocalFile():
                lp = url.toLocalFile()
                if lp and Path(lp).is_file():
                    paths.append(lp)
        return paths

    def dragEnterEvent(self, event) -> None:
        if self._extract_dropped_local_paths(event.mimeData()):
            event.acceptProposedAction()
            self._run_js("setFileDropActive", True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._run_js("setFileDropActive", False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._run_js("setFileDropActive", False)
        paths = self._extract_dropped_local_paths(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.attach_local_files(paths)
        else:
            event.ignore()

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if etype == QEvent.Type.DragEnter:
            if self._extract_dropped_local_paths(event.mimeData()):
                event.acceptProposedAction()
                self._run_js("setFileDropActive", True)
                return True
        elif etype == QEvent.Type.DragLeave:
            self._run_js("setFileDropActive", False)
        elif etype == QEvent.Type.Drop:
            self._run_js("setFileDropActive", False)
            paths = self._extract_dropped_local_paths(event.mimeData())
            if paths:
                event.acceptProposedAction()
                self.attach_local_files(paths)
                return True
        return super().eventFilter(obj, event)

    def attach_local_files(self, paths: List[str]) -> Dict[str, Any]:
        """读取用户选择或拖入的本地文件，支持一次多图与多文本文件并行附加并推送前端。"""
        from providers import inspect_local_file

        text_files: List[Dict[str, Any]] = []
        image_items: List[Dict[str, str]] = []
        errors: List[str] = []

        max_files = 8
        if len(paths) > max_files:
            extra_cnt = len(paths) - max_files
            lang = (self.cfg.get("ui") or {}).get("lang", "zh")
            errors.append(
                f"Max {max_files} items at once ({extra_cnt} ignored)"
                if lang == "en" else
                f"单次最多附加 {max_files} 个文件/图片，已忽略其余 {extra_cnt} 个"
            )

        for raw_path in paths[:max_files]:
            info = inspect_local_file(raw_path)
            if not info.get("ok"):
                errors.append(f"{info.get('name', Path(raw_path).name)}：{info.get('error', '读取失败')}")
                continue
            if info["kind"] == "image":
                data_url, dim = encode_thumbnail_data_url(info["path"], max_w=180, max_h=180)
                image_items.append({
                    "path": info["path"],
                    "name": info["name"],
                    "data_url": data_url,
                    "dim": dim,
                })
            elif info["kind"] == "text":
                text_files.append({
                    "name": info["name"],
                    "path": info["path"],
                    "size_label": info["size_label"],
                    "char_count": info["char_count"],
                    "truncated": bool(info["truncated"]),
                    "content": info["content"],
                })

        payload = {
            "files": text_files,
            "images": image_items,
            "image": image_items[0] if image_items else None,
            "errors": errors,
        }
        self._run_js("onLocalFilesAttached", payload)
        return payload

    def attach_clipboard_image(self) -> bool:
        """读取系统剪贴板中的图片并落盘追加至多图方砖（支持 Ctrl+V 直接贴图）。"""
        import tempfile
        import time

        app = QApplication.instance()
        if app is None:
            return False
        cb = app.clipboard()
        if cb is None:
            return False
        img = cb.image()
        if img.isNull():
            pix = cb.pixmap()
            if pix.isNull():
                return False
            img = pix.toImage()
        if img.isNull():
            return False

        raw_dir = str((self.cfg.get("capture") or {}).get("screenshot_dir") or "~/Pictures/QuickAsk")
        save_dir = Path(raw_dir).expanduser()
        fname = f"paste_{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}.png"
        saved_path = ""
        for target_dir in (save_dir, Path(tempfile.gettempdir()) / "QuickAsk"):
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                out_path = target_dir / fname
                if img.save(str(out_path), "PNG"):
                    saved_path = str(out_path)
                    break
            except OSError:
                continue
        if not saved_path:
            return False
        data_url, dim = encode_thumbnail_data_url(saved_path, max_w=180, max_h=180)
        item = {
            "path": saved_path,
            "name": Path(saved_path).name,
            "data_url": data_url,
            "dim": dim,
        }
        self._run_js("onLocalFilesAttached", {"files": [], "images": [item], "image": item, "errors": []})
        return True

    def _run_js(self, fn_name: str, *args: Any) -> None:
        if not self._web_ready:
            return
        serialized = ", ".join(json.dumps(a, ensure_ascii=False) for a in args)
        self.web.page().runJavaScript(f"window.QuickAskUI && window.QuickAskUI.{fn_name}({serialized});")

    def _run_async(self, fn: Callable[[], Any], on_done: Callable[[Any], None]) -> None:
        if self._closing:
            return
        worker = _AsyncCallWorker(fn, self)
        self._async_workers.append(worker)

        def _cleanup(w: _AsyncCallWorker = worker) -> None:
            if w in self._async_workers:
                self._async_workers.remove(w)
            w.deleteLater()

        def _finish(result: Any) -> None:
            if not self._closing:
                on_done(result)

        worker.finished.connect(_cleanup)
        worker.completed.connect(_finish)
        worker.start()

    def _request_codex_usage(self, model_id, force):
        import shutil
        from codex_session import POOL, _auth_stamp
        from providers import _codex_environment, _hidden_subprocess_kwargs

        options = self.cfg.get("providers", {}).get("codex_cli") or {}
        exe = options.get("exe_path") or shutil.which("codex")
        if not exe or not options:
            self._run_js("onUsage", model_id, None)
            return
        self._quota_target = model_id
        if getattr(self, "_quota_pending", False):
            return
        cached = getattr(self, "_quota_cache", None)
        env = _codex_environment(options)
        stamp = _auth_stamp(env)
        if cached and (cached[0] != stamp or getattr(POOL, "auth_changed", None) and POOL.auth_changed.is_set()):
            self._quota_cache = cached = None
        if not force and cached and time.monotonic() - cached[1] < 60:
            self._run_js("onUsage", model_id, cached[2])
            return

        self._quota_pending = True

        def read():
            if not force and not POOL.ready.is_set():
                for _ in range(60):
                    if self._closing or POOL.closed.is_set() or POOL.ready.wait(.25):
                        break
            if self._closing:
                return None
            return POOL.quota(exe, env, _hidden_subprocess_kwargs(), force)

        def done(windows):
            self._quota_pending = False
            if windows:
                value = {"windows": windows, "updated": time.strftime("%H:%M:%S")}
                self._quota_cache = (_auth_stamp(env), time.monotonic(), value)
            else:
                value = None
            self._run_js("onUsage", self._quota_target, value)

        self._run_async(read, done)

    def request_usage(self, model_id: str, force: bool) -> None:
        from providers import _resolve_secret, deepseek_balance, direct_service, get_provider_configs

        if not self.isVisible():
            return
        self._active_balance_key = None
        model = next((m for m in self.cfg.get("models") or []
                      if isinstance(m, dict) and m.get("id") == model_id), None)
        provider = model.get("provider", "agy") if model else None
        pcfg = get_provider_configs(self.cfg).get(provider)
        service = direct_service(pcfg, provider) if pcfg else ""
        if pcfg and pcfg.get("type") in ("codex_cli", "chatgpt_plan"):
            self._request_codex_usage(model_id, force)
            return
        if service == "gemini" and self.usage_summary:
            self._run_async(lambda: self.usage_summary(provider), lambda result: self._run_js("onUsage", model_id, result))
            return
        key = _resolve_secret(pcfg.get("api_key", "")) if service == "deepseek" else None
        if not key:
            self._run_js("onUsage", model_id, None)
            return
        digest = hashlib.sha256(key.encode()).digest()
        self._active_balance_key = digest
        previous = self._balance_cache.get(digest)
        if digest in self._balance_pending:
            self._balance_pending[digest] = model_id
            return
        if not force and previous and time.monotonic() - previous["checked"] < 300:
            self._run_js("onUsage", model_id, previous)
            return
        self._balance_pending[digest] = model_id

        def completed(result: Any) -> None:
            target = self._balance_pending.pop(digest)
            if result:
                value = {**result, "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
            else:
                value = {**(previous or {}), "failed": True}
            value["checked"] = time.monotonic()
            self._balance_cache[digest] = value
            if self._active_balance_key == digest:
                self._run_js("onUsage", target, value)

        self._run_async(lambda: deepseek_balance(key, (pcfg.get("proxy") or "").strip()), completed)

    def scan_models_async(self) -> None:
        from providers import scan_available_models

        cfg_snap = json.loads(json.dumps(self.cfg))
        self._run_async(
            lambda: scan_available_models(cfg_snap, refresh_codex=True),
            lambda res: self._run_js("onModelsScanned", res or {"count": 0, "configured_count": 0, "models": []}),
        )

    def test_provider_async(self, data: Dict[str, Any]) -> None:
        from i18n import resolve_lang
        from providers import test_and_fetch_provider_models

        cfg_snap = json.loads(json.dumps(self.cfg))
        payload_snap = dict(data or {})
        lang = resolve_lang(cfg_snap)
        self._run_async(
            lambda: test_and_fetch_provider_models(cfg_snap, payload_snap, lang=lang),
            lambda res: self._run_js("onProviderTested", res or {"ok": False, "models": [], "error": "Test failed"}),
        )

    def check_network_async(self, *, show_toast: bool = True) -> None:
        from providers import evaluate_network_health

        proxy_url = (self.cfg.get("agy") or {}).get("proxy", "")
        proxy_label = self.cfg.get("proxy_label", "")
        fn_name = "onNetworkEvaluated" if show_toast else "onNetworkSilentUpdate"
        self._run_async(
            lambda: evaluate_network_health(proxy_url, proxy_label),
            lambda res: res and self._run_js(fn_name, res),
        )

    def check_updates_async(self, *, force: bool = False) -> None:
        from i18n import resolve_lang
        from updater import check_for_updates

        cfg_snap = json.loads(json.dumps(self.cfg))
        lang = resolve_lang(cfg_snap)
        cfg_dir = self._config_path.parent if self._config_path else Path.home() / ".quickask"

        def _on_done(res: Any) -> None:
            if not isinstance(res, dict):
                if force:
                    self._run_js("onUpdateStatus", {
                        "ok": False,
                        "manual": True,
                        "error": "Update check failed." if lang == "en" else "检查更新失败，请稍后重试。",
                    })
                return
            if res.get("skipped") and not force:
                return
            res_payload = dict(res)
            res_payload["manual"] = bool(force)
            self._latest_update_info = res_payload
            if self._web_ready:
                self._run_js("onUpdateStatus", res_payload)

        self._run_async(
            lambda: check_for_updates(cfg_snap, cfg_dir, lang=lang, force=force),
            _on_done,
        )

    def start_update_install(self) -> None:
        import webbrowser
        from i18n import resolve_lang
        from updater import GITHUB_RELEASES_PAGE, get_install_dir, is_trusted_download_url

        lang = resolve_lang(self.cfg)
        en = lang == "en"
        info = self._latest_update_info or {}
        if self._update_dl_worker is not None and self._update_dl_worker.isRunning():
            return

        if not info.get("can_auto_install"):
            target = str(info.get("download_url") or info.get("release_url") or GITHUB_RELEASES_PAGE).strip()
            if not is_trusted_download_url(target):
                target = GITHUB_RELEASES_PAGE
            try:
                webbrowser.open(target)
            except Exception:
                pass
            msg = (
                "Opened GitHub Releases page (source/non-Windows builds update manually)."
                if en else
                "已打开 GitHub 发布页（源码运行或非 Windows 打包版请手动覆盖更新）。"
            )
            self._run_js("onUpdateInstallResult", {"ok": True, "restarting": False, "message": msg})
            return

        dl_url = str(info.get("download_url") or "").strip()
        asset_name = str(info.get("asset_name") or "QuickAsk-Windows-x64.zip").strip()
        proxy_url = str(((self.cfg.get("agy") or {}).get("proxy") or "")).strip()
        install_dir = get_install_dir()

        worker = _UpdateDownloadWorker(
            download_url=dl_url,
            asset_name=asset_name,
            proxy_url=proxy_url,
            install_dir=install_dir,
            lang=lang,
            parent=self,
        )
        self._update_dl_worker = worker
        worker.progress.connect(lambda pct, dl, total: self._run_js("onUpdateProgress", {
            "percent": pct,
            "downloaded": dl,
            "total": total,
        }))

        def _on_finished(res: Dict[str, Any]) -> None:
            if self._closing:
                return
            self._run_js("onUpdateInstallResult", res)
            if res.get("ok") and res.get("restarting"):
                QTimer.singleShot(450, self.update_restart_requested.emit)

        def _cleanup_download():
            if self._update_dl_worker is worker:
                self._update_dl_worker = None
            worker.deleteLater()

        worker.finished.connect(_cleanup_download)
        worker.finished_result.connect(_on_finished)
        worker.start()

    def show_workspace_menu(self, anchor: QPoint) -> None:
        from agent_tools import recent_workspace_dirs
        from i18n import resolve_lang, t

        agent_cfg = self.cfg.get("agent") or {}
        paths = recent_workspace_dirs(agent_cfg)
        if not paths:
            self._bridge.pickWorkspaceDir()
            return

        lang = resolve_lang(self.cfg)
        current = recent_workspace_dirs({"workspace_dir": agent_cfg.get("workspace_dir")})
        menu = self.web.create_popup_menu()
        menu.setToolTipsVisible(True)
        menu.addSection(t("workspace_recent", lang))
        for path in paths:
            label = menu.fontMetrics().elidedText(path, Qt.TextElideMode.ElideMiddle, 440)
            action = menu.addAction(label.replace("&", "&&"))
            action.setToolTip(path)
            action.setCheckable(True)
            action.setChecked(path in current)
            action.setEnabled(path not in current)
            action.triggered.connect(lambda _checked=False, folder=path: self.workspace_dir_changed.emit(folder))
        menu.addSeparator()
        menu.addAction(t("workspace_browse", lang), self._bridge.pickWorkspaceDir)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.web.mapToGlobal(anchor))

    def _on_web_ready(self) -> None:
        from i18n import resolve_lang
        from platform_utils import is_auto_start_enabled, is_keyring_available
        from providers import (
            BUILTIN_PERSONAS,
            extract_appearance_settings,
            extract_assistant_settings,
            extract_context_settings,
            find_unreadable_keyring_providers,
            resolve_available_models,
        )
        from updater import APP_VERSION, is_frozen_app

        self._web_ready = True
        lang = resolve_lang(self.cfg)
        models = resolve_available_models(self.cfg)
        keyring_warnings = find_unreadable_keyring_providers(self.cfg)
        default_model = (
            self.cfg.get("default_model")
            or (self.cfg.get("agy") or {}).get("default_model")
            or (models[0]["id"] if models else "")
        )
        ctx_cfg = extract_context_settings(self.cfg)
        app_cfg = extract_appearance_settings(self.cfg)
        asst_cfg = extract_assistant_settings(self.cfg)
        hotkeys = self.cfg.get("hotkeys") or {}
        capture_cfg = self.cfg.get("capture") or {}
        agent_cfg = self.cfg.get("agent") or {}
        init_payload = {
            "native_frame": self._native_frame,
            "app_version": APP_VERSION,
            "is_frozen": is_frozen_app(),
            "personas": list(BUILTIN_PERSONAS),
            "models": models,
            "default_model": default_model,
            "theme": self.cfg["ui"].get("theme", "dark"),
            "pinned": self._pinned,
            "lang": lang,
            "agent": {
                "enabled": bool(agent_cfg.get("enabled", False)),
                "workspace_dir": str(agent_cfg.get("workspace_dir") or ""),
            },
            "keyring_available": is_keyring_available(),
            "keyring_warnings": keyring_warnings,
            "config_path": str(self._config_path) if self._config_path else "",
            "hotkey_conflicts": self._hotkey_conflicts,
            "settings": {
                "system_prompt": self.cfg.get("system_prompt", ""),
                "assistant": asst_cfg,
                "history_turns": ctx_cfg["history_turns"],
                "memory_enabled": (self.cfg.get("context") or {}).get("memory_enabled") is True,
                "max_tokens": ctx_cfg["max_tokens"],
                "hotkey_smart": hotkeys.get("smart_ask", "Alt+Q"),
                "hotkey_region": hotkeys.get("region_capture", "Alt+Shift+Q"),
                "video_enabled": os.name == "nt",
                **{k: self.cfg.get("video", {}).get(k, v) for k, v in (
                    ("video_toggle", "F8"), ("video_back", "F7"), ("video_forward", "F9"), ("video_next", "F10"), ("video_pass", "Alt+X"),
                    ("video_seconds", 5), ("video_opacity", 100))},
                "hotkey_toggle": hotkeys.get("toggle_popup", "Ctrl+Alt+Q"),
                "low_balance": self.cfg["ui"].get("low_balance", 0),
                "instant": (self.cfg.get("ui") or {}).get("instant") is True,
                "has_proxy": False,
                "proxy_type": "直连",
                "proxy_label": "直连",
                "net_score": 88,
                "screenshot_dir": capture_cfg.get("screenshot_dir", ""),
                "retention_days": self._safe_retention_days(capture_cfg),
                "auto_start": is_auto_start_enabled(),
                "lang": lang,
                "opacity": app_cfg["opacity"],
                "font_size": app_cfg["font_size"],
                "accent_color": app_cfg["accent_color"],
                "text_contrast": app_cfg["text_contrast"],
                "ocean_bg": app_cfg["ocean_bg"],
                "bg_scene": app_cfg["bg_scene"],
                "bg_params": app_cfg["bg_params"],
                "density": app_cfg["density"],
                "shark_count": app_cfg["shark_count"],
                "fish_count": app_cfg["fish_count"],
                "greetings": app_cfg["greetings"],
            },
        }
        self._run_js("initConfig", init_payload)
        if self._latest_update_info is not None:
            self._run_js("onUpdateStatus", self._latest_update_info)
        # 冷启动零阻塞：先渲染首屏，再后台异步探测真实网络状态并静默更新
        self.check_network_async(show_toast=False)
        if self._pending_opens:
            queued = list(self._pending_opens)
            self._pending_opens.clear()
            for data in queued:
                self._apply_open_context(data)
        if self._pending_settings_pane is not None:
            pane = self._pending_settings_pane
            self._pending_settings_pane = None
            self._run_js("openSettings", pane)

    @staticmethod
    def _safe_retention_days(capture_cfg: Dict[str, Any]) -> int:
        try:
            return max(0, min(365, int(capture_cfg.get("retention_days", 7))))
        except (TypeError, ValueError):
            return 7

    # -------------------------------------------------------------------------
    # 对外 API（与 app.py 及后续 agy_backend.py 保持一致）
    # -------------------------------------------------------------------------

    def open_with_context(
        self,
        *,
        source_label: str = "桌面",
        selected_text: str = "",
        image_path: str = "",
        image_paths: Optional[List[str]] = None,
        anchor: Optional[QPoint] = None,
        reset_chat: bool = True,
        append_image: bool = False,
        center_screen: bool = False,
        preserve_position: bool = False,
        elevate_above_topmost: Optional[bool] = None,
    ) -> None:
        if reset_chat:
            self._stop_demo()
            self.stop_requested.emit()
        all_paths: List[str] = []
        if image_paths:
            for p in image_paths:
                sp = str(p or "").strip()
                if sp and sp not in all_paths:
                    all_paths.append(sp)
        if image_path and image_path.strip() and image_path.strip() not in all_paths:
            all_paths.insert(0, image_path.strip())

        encoded_images: List[Dict[str, str]] = []
        for sp in all_paths:
            u, d = encode_thumbnail_data_url(sp, max_w=180, max_h=180)
            encoded_images.append({
                "path": sp,
                "name": Path(sp).name,
                "data_url": u,
                "dim": d,
            })
        first_img = encoded_images[0] if encoded_images else None
        if center_screen:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            target_anchor = screen.availableGeometry().center() if screen is not None else QCursor.pos()
        else:
            target_anchor = anchor or QCursor.pos()
        data = {
            "source": source_label or "桌面",
            "selected_text": selected_text.strip(),
            "image_path": first_img["path"] if first_img else "",
            "image_name": first_img["name"] if first_img else "",
            "image_data_url": first_img["data_url"] if first_img else "",
            "image_dim": first_img["dim"] if first_img else "",
            "images": encoded_images,
            "reset_chat": bool(reset_chat),
            "append_image": bool(append_image),
            "_anchor": target_anchor,
        }
        if not preserve_position and not (append_image and self.isVisible()):
            self._position_near(data["_anchor"])
        self.bring_to_front_native(elevate_above_topmost=elevate_above_topmost)

        if self._web_ready:
            self._apply_open_context(data)
        else:
            if reset_chat:
                self._pending_opens.clear()
            self._pending_opens.append(data)

    def _apply_open_context(self, data: Dict[str, Any]) -> None:
        js_data = {k: v for k, v in data.items() if not k.startswith("_")}
        self._run_js("openContext", js_data)
        self.web.setFocus()

    def open_settings(
        self,
        pane: str = "general",
        anchor: Optional[QPoint] = None,
        *,
        elevate_above_topmost: Optional[bool] = None,
    ) -> None:
        """打开浮窗并直达指定设置面板，兼容首次冷启动 WebView 尚未就绪与置顶画板并存场景。"""
        target_pane = pane if pane in ("general", "appearance", "models") else "general"
        if not self.isVisible():
            self._position_near(anchor or QCursor.pos())
        self.bring_to_front_native(elevate_above_topmost=elevate_above_topmost)

        if self._web_ready:
            self._run_js("openSettings", target_pane)
            self.web.setFocus()
        else:
            self._pending_settings_pane = target_pane

    def set_status(self, text: str) -> None:
        self._run_js("toast", text)

    def capture_screen_excluding_self(self, save_dir: Path) -> str:
        """智能共享屏幕实时抓帧：自动排除 QuickAsk 悬浮窗自身并轻量压缩保存，返回图片路径。"""
        import tempfile
        import time

        screen = QGuiApplication.screenAt(self.frameGeometry().center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return ""

        excluded_via_affinity = False
        hwnd = int(self.winId()) if self.isVisible() else 0
        if os.name == "nt" and hwnd:
            from platform_utils import set_window_display_affinity_native

            # WDA_EXCLUDEFROMCAPTURE = 0x11：64 位安全调用，抓屏时自动隐去本浮窗且肉眼不闪烁
            if set_window_display_affinity_native(hwnd, 0x00000011):
                excluded_via_affinity = True
                QApplication.processEvents()

        prev_opacity = self.windowOpacity()
        hid_for_fallback = False
        try:
            if self.isVisible() and not excluded_via_affinity:
                self.setWindowOpacity(0.0)
                hid_for_fallback = True
                QApplication.processEvents()
            pix = screen.grabWindow(0)
        finally:
            if excluded_via_affinity and hwnd:
                from platform_utils import set_window_display_affinity_native

                set_window_display_affinity_native(hwnd, 0x00000000)
            if hid_for_fallback:
                self.setWindowOpacity(prev_opacity if prev_opacity > 0 else 1.0)
                QApplication.processEvents()

        if pix.isNull():
            return ""

        if pix.width() > 1600:
            pix = pix.scaledToWidth(1600, Qt.TransformationMode.SmoothTransformation)

        fname = f"live_screen_{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}.jpg"
        for target_dir in (save_dir, Path(tempfile.gettempdir()) / "QuickAsk"):
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                out_path = target_dir / fname
                if pix.save(str(out_path), "JPEG", 82):
                    return str(out_path)
            except OSError:
                continue
        return ""

    def set_step(self, step_idx: int, visible: bool = True) -> None:
        self._run_js("setStep", step_idx, visible)

    def append_assistant_delta(self, delta: str) -> None:
        self._run_js("appendDelta", delta)

    def emit_tool_event(self, ev: Dict[str, Any]) -> None:
        self._run_js("onToolEvent", ev)

    def emit_tool_approval(self, req: Dict[str, Any]) -> None:
        self._run_js("onToolApprovalRequested", req)

    def emit_tool_undo_result(self, res: Dict[str, Any]) -> None:
        self._run_js("onToolUndoResult", res)

    def emit_question_request(self, req: Dict[str, Any]) -> None:
        self._run_js("onQuestionRequested", req)

    def append_error(self, error_text: str) -> None:
        self._run_js("appendError", error_text)

    def finish_response(self, status_text: str = "") -> None:
        self._stop_demo()
        self._run_js("finishStream", status_text)

    def start_demo_stream(self, payload: Dict[str, Any]) -> None:
        """预览模式下的极简克制流式回答示例（第 2 阶段切换为真实 agy.exe）。"""
        self._stop_demo()
        ctx_note = ""
        if payload.get("image_path"):
            ctx_note = f"已载入截图 `{Path(payload['image_path']).name}`。"
        elif payload.get("selected_text"):
            snip = payload["selected_text"].replace("\n", " ")[:36]
            ctx_note = f"已引用文本 `{snip}`。"

        self._demo_buffer = (
            f"{ctx_note}当前以 **预览模式** 运行；完成界面验收后将接入 `agy.exe` 实时作答。\n"
            "```python\n"
            "def clamp_ratio(x: float = 0.5) -> bool:\n"
            '    return 0.0 < x <= 1.0  # keep in bounds\n'
            "```"
        )
        self._demo_cursor = 0
        self._demo_phase_ticks = 0
        self.set_step(0, True)
        self._demo_timer.start()

    def _on_demo_tick(self) -> None:
        self._demo_phase_ticks += 1
        # 前 20 帧展示极简思考指示，随后平滑吐字
        if self._demo_phase_ticks == 8:
            self.set_step(1, True)
            return
        if self._demo_phase_ticks < 20:
            return
        if self._demo_cursor >= len(self._demo_buffer):
            self.finish_response("")
            return
        step = 6
        chunk = self._demo_buffer[self._demo_cursor : self._demo_cursor + step]
        self._demo_cursor += step
        self.append_assistant_delta(chunk)

    def start_window_drag(self, cursor_pos: Optional[QPoint] = None) -> None:
        """启动非阻塞窗口拖动：通过主事件循环高频同步全局光标位移，不冻结 WebView 动画帧。"""
        btn_down = is_left_mouse_button_down()
        if os.name == "nt" and cursor_pos is None and not btn_down:
            # 快速点击后 QWebChannel 到达时鼠标已松开：直接拒绝启动拖动，防止粘死鼠标
            self._run_js("endDragVisual")
            return
        cur = cursor_pos if cursor_pos is not None else QCursor.pos()
        pos = self.pos()
        self._dragging = True
        self._drag_win_origin = (pos.x(), pos.y())
        self._drag_cursor_origin = (cur.x(), cur.y())
        self._drag_started_with_lbutton = btn_down
        if not self._drag_timer.isActive():
            self._drag_timer.start()

    def stop_window_drag(self) -> None:
        was_dragging = self._dragging
        self._dragging = False
        self._drag_started_with_lbutton = False
        if self._drag_timer.isActive():
            self._drag_timer.stop()
        if was_dragging:
            self._run_js("endDragVisual")

    def _on_drag_tick(self) -> None:
        if not self._dragging:
            self.stop_window_drag()
            return
        if self._drag_started_with_lbutton and not is_left_mouse_button_down():
            self.stop_window_drag()
            return
        cur = QCursor.pos()
        target_x, target_y = compute_drag_position(
            self._drag_win_origin,
            self._drag_cursor_origin,
            (cur.x(), cur.y()),
        )
        if target_x != self.x() or target_y != self.y():
            self.move(target_x, target_y)

    def start_window_resize(self, cursor_pos: Optional[QPoint] = None) -> None:
        """启动右下角丝滑缩放：拖拽期间用 ~1.3ms 纯 Qt 圆角轮廓实时预览，松手一次性完成 WebEngine 缩放。"""
        self.stop_window_drag()
        btn_down = is_left_mouse_button_down()
        if os.name == "nt" and cursor_pos is None and not btn_down:
            self._run_js("endResizeVisual")
            return
        cur = cursor_pos if cursor_pos is not None else QCursor.pos()
        screen = QGuiApplication.screenAt(self.frameGeometry().center()) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            # 下限至少保留当前窗口宽高，防止窗口贴近右/下边缘点击缩放手柄时被瞬间压扁
            max_w = max(MIN_PANEL_W, self.width(), avail.right() - self.x() + 1)
            max_h = max(MIN_PANEL_H, self.height(), avail.bottom() - self.y() + 1)
        else:
            max_w = max(1400, self.width())
            max_h = max(960, self.height())
        self._resizing = True
        self._user_resized = True
        self._resize_win_size = (self.width(), self.height())
        self._resize_target_size = (self.width(), self.height())
        self._resize_cursor_origin = (cur.x(), cur.y())
        self._resize_max_size = (max_w, max_h)
        self._resize_started_with_lbutton = btn_down

        ui_cfg = self.cfg.get("ui") or {}
        self._resize_overlay.configure_style(
            str(ui_cfg.get("accent_color") or "#38BDF8"),
            ui_cfg.get("theme") == "light",
        )
        self._resize_overlay.setGeometry(self.x(), self.y(), self.width(), self.height())
        self._resize_overlay.show()
        self._resize_overlay.raise_()
        if not self._resize_timer.isActive():
            self._resize_timer.start()

    def stop_window_resize(self) -> None:
        was_resizing = self._resizing
        self._resizing = False
        self._resize_started_with_lbutton = False
        if self._resize_timer.isActive():
            self._resize_timer.stop()
        if self._resize_overlay.isVisible():
            self._resize_overlay.hide()
        if was_resizing:
            final_w, final_h = self._resize_target_size
            if final_w >= MIN_PANEL_W and final_h >= MIN_PANEL_H:
                if final_w != self.width() or final_h != self.height():
                    self.resize(final_w, final_h)
            self._run_js("endResizeVisual")
            QTimer.singleShot(60, lambda: self._run_js("onDisplayMetricsChanged"))

    def _on_resize_tick(self) -> None:
        if not self._resizing:
            self.stop_window_resize()
            return
        if self._resize_started_with_lbutton and not is_left_mouse_button_down():
            self.stop_window_resize()
            return
        cur = QCursor.pos()
        new_w, new_h = compute_resize_size(
            self._resize_win_size,
            self._resize_cursor_origin,
            (cur.x(), cur.y()),
            min_size=(MIN_PANEL_W, MIN_PANEL_H),
            max_size=self._resize_max_size,
        )
        if (new_w, new_h) != self._resize_target_size:
            self._resize_target_size = (new_w, new_h)
            self._resize_overlay.setGeometry(self.x(), self.y(), new_w, new_h)
            self._resize_overlay.update()

    def _stop_demo(self) -> None:
        self._demo_timer.stop()

    def closeEvent(self, event) -> None:
        self._closing = True
        self._temp_topmost_recheck_timer.stop()
        self._stop_demo()
        self.stop_window_drag()
        self.stop_window_resize()
        self.hotkey_recording_changed.emit(False)
        if hasattr(self, "_resize_overlay") and self._resize_overlay is not None:
            self._resize_overlay.hide()
            self._resize_overlay.close()
        for worker in [self._update_dl_worker, *self._async_workers]:
            if worker is not None and worker.isRunning():
                worker.requestInterruption()
        super().closeEvent(event)

    def _can_hide(self, *, automatic: bool, initial: bool = False) -> bool:
        if (self._closing or not self._web_ready or not self.isVisible() or self._dragging
                or self._resizing or self._demo_timer.isActive() or self.hide_blocked()):
            return False
        if not automatic:
            return self.isActiveWindow()
        return (self.cfg["ui"].get("instant") is True and not self._pinned
                and (initial or not self._is_self_or_owned_active()))

    def _request_safe_hide(self, *, automatic: bool) -> None:
        if not self._can_hide(automatic=automatic):
            return
        epoch = self._hide_epoch

        def checked(idle: Any) -> None:
            # WebEngine 异步返回时可能已经重新聚焦或开始新请求。
            if idle is True and epoch == self._hide_epoch and self._can_hide(automatic=automatic):
                self._run_js("onPopupHidden")
                self.hide()

        self.web.page().runJavaScript("window.QuickAskUI?.canHidePopup()", checked)

    def toggle_visibility(self) -> None:
        if self.isVisible() and self.isActiveWindow():
            self._request_safe_hide(automatic=False)
            return
        self._hide_epoch += 1
        self._hide_timer.stop()
        if not self.isVisible() and not self._web_ready:
            self.open_with_context(reset_chat=False)
            return
        if not self.isVisible() and not getattr(self, "_shown_once", False):
            self._position_near(QCursor.pos())
        self.bring_to_front_native()
        self._run_js("resumePopup")

    def hide_popup(self) -> None:
        self.stop_window_drag()
        self.stop_window_resize()
        self._stop_demo()
        self.stop_requested.emit()
        self.hotkey_recording_changed.emit(False)
        self._run_js("onPopupHidden")
        self.hide()

    def _position_near(self, anchor: QPoint) -> None:
        screen = QGuiApplication.screenAt(anchor) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        wh = self.windowHandle()
        if wh is not None and wh.screen() is not screen:
            wh.setScreen(screen)
        if not self._user_resized:
            win_w, win_h = self._calc_target_size(screen)
        else:
            win_w, win_h = clamp_panel_to_screen((self.width(), self.height()), (avail.width(), avail.height()))
        if self.width() != win_w or self.height() != win_h:
            self.resize(win_w, win_h)
        win_w, win_h = self.width(), self.height()
        x = anchor.x() - win_w // 2
        y = anchor.y() - win_h // 2
        x = max(avail.left(), min(x, avail.right() - win_w + 1))
        y = max(avail.top(), min(y, avail.bottom() - win_h + 1))
        self.move(x, y)
        self._last_screen_dpr = float(screen.devicePixelRatio() or 1.0)
