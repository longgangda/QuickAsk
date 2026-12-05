# -*- coding: utf-8 -*-
"""
无损划词捕获、前台来源窗口识别与高 DPI 透明框选截屏模块。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import tempfile
import time
from typing import Optional, Tuple

from PyQt5.QtCore import QMimeData, QPoint, QRect, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QWidget


@dataclass
class ForegroundWindowInfo:
    hwnd: int
    title: str
    process_name: str

    @property
    def display_label(self) -> str:
        name = self.process_name.removesuffix(".exe") if self.process_name else ""
        if name and self.title:
            short_title = self.title if len(self.title) <= 24 else self.title[:23] + "…"
            return f"{name} · {short_title}"
        return name or self.title or "桌面"


# =============================================================================
# Win32 API：前台窗口识别、剪贴板序列号、安全模拟 Ctrl+C
# =============================================================================

if os.name == "nt":
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL = 0x11
    VK_MENU = 0x12
    VK_SHIFT = 0x10
    VK_LWIN = 0x5B
    VK_RWIN = 0x5C
    VK_C = 0x43
    VK_Q = 0x51

    ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("_pad", ctypes.c_byte * 32)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


def enable_per_monitor_dpi_awareness() -> None:
    """在创建 Qt 应用前开启 Windows Per-Monitor V2 DPI 感知，确保高分屏截图 0 偏移。"""
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def get_foreground_window_info() -> ForegroundWindowInfo:
    """获取当前前台窗口的句柄、标题与进程名，作为隐式上下文。"""
    if os.name != "nt":
        return ForegroundWindowInfo(0, "", "")
    hwnd = int(_user32.GetForegroundWindow() or 0)
    if not hwnd:
        return ForegroundWindowInfo(0, "", "")

    title_buf = ctypes.create_unicode_buffer(512)
    _user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
    title = title_buf.value.strip()

    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc_name = ""
    if pid.value:
        handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if handle:
            try:
                pbuf = ctypes.create_unicode_buffer(512)
                psz = wintypes.DWORD(len(pbuf))
                if _kernel32.QueryFullProcessImageNameW(handle, 0, pbuf, ctypes.byref(psz)):
                    proc_name = os.path.basename(pbuf.value)
            finally:
                _kernel32.CloseHandle(handle)
    return ForegroundWindowInfo(hwnd=hwnd, title=title, process_name=proc_name)


def _send_key_events(events: list[Tuple[int, int]]) -> None:
    if os.name != "nt" or not events:
        return
    arr = (_INPUT * len(events))()
    for i, (vk, flags) in enumerate(events):
        arr[i].type = INPUT_KEYBOARD
        arr[i].u.ki.wVk = vk
        arr[i].u.ki.wScan = 0
        arr[i].u.ki.dwFlags = flags
        arr[i].u.ki.time = 0
        arr[i].u.ki.dwExtraInfo = 0
    _user32.SendInput(len(events), ctypes.byref(arr), ctypes.sizeof(_INPUT))


def _release_hotkey_modifiers(extra_vk: int = VK_Q if os.name == "nt" else 0) -> None:
    """在模拟 Ctrl+C 前释放用户可能尚未松开的修饰键与热键主键，避免变成组合误触。"""
    if os.name != "nt":
        return
    release = []
    vks = [VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN]
    if extra_vk and extra_vk not in vks:
        vks.append(extra_vk)
    for vk in vks:
        if _user32.GetAsyncKeyState(vk) & 0x8000:
            release.append((vk, KEYEVENTF_KEYUP))
    if release:
        _send_key_events(release)
        time.sleep(0.025)


def capture_selected_text_lossless(wait_ms: int = 130, hotkey_vk: int = 0) -> str:
    """
    无损抓取当前选中文字：
    1. 记录当前剪贴板序列号并备份原纯文本/图片；
    2. 释放热键修饰键后模拟发送 Ctrl+C；
    3. 仅当剪贴板序列号确实递增时才认定抓到了新选中文字，避免误读历史剪贴板；
    4. 抓完后立即还原用户原有剪贴板。
    """
    if os.name != "nt":
        return ""
    app = QApplication.instance()
    if app is None:
        return ""

    clipboard = app.clipboard()
    mime = clipboard.mimeData()
    had_text = mime.hasText() if mime else False
    had_image = mime.hasImage() if mime else False
    old_text = clipboard.text() if had_text else None
    old_image = clipboard.image() if (had_image and not had_text) else None

    # 尽可能克隆安全剪贴板格式（含 HTML/文件路径列表），减少富格式丢失
    backup_mime: Optional[QMimeData] = None
    if mime is not None:
        safe_formats = ("text/plain", "text/html", "text/uri-list")
        cloned = QMimeData()
        copied_any = False
        for fmt in safe_formats:
            if mime.hasFormat(fmt):
                cloned.setData(fmt, mime.data(fmt))
                copied_any = True
        if had_image and not copied_any and old_image is not None and not old_image.isNull():
            cloned.setImageData(old_image)
            copied_any = True
        if copied_any:
            backup_mime = cloned

    seq_before = int(_user32.GetClipboardSequenceNumber())

    _release_hotkey_modifiers(hotkey_vk or VK_Q)
    _send_key_events([
        (VK_CONTROL, 0),
        (VK_C, 0),
        (VK_C, KEYEVENTF_KEYUP),
        (VK_CONTROL, KEYEVENTF_KEYUP),
    ])

    deadline = time.monotonic() + max(0.06, wait_ms / 1000.0)
    seq_changed = False
    while time.monotonic() < deadline:
        app.processEvents()
        if int(_user32.GetClipboardSequenceNumber()) != seq_before:
            seq_changed = True
            break
        time.sleep(0.012)

    if not seq_changed:
        return ""

    time.sleep(0.015)
    app.processEvents()
    new_text = clipboard.text().strip()

    # 立即无损还原原剪贴板内容
    try:
        if backup_mime is not None:
            clipboard.setMimeData(backup_mime)
        elif old_text is not None:
            clipboard.setText(old_text)
        elif old_image is not None and not old_image.isNull():
            clipboard.setImage(old_image)
        else:
            clipboard.clear()
    except Exception:
        try:
            if old_text is not None:
                clipboard.setText(old_text)
            elif old_image is not None and not old_image.isNull():
                clipboard.setImage(old_image)
        except Exception:
            pass

    return new_text


# =============================================================================
# 高 DPI 多屏透明框选截屏器
# =============================================================================

def compute_physical_crop_rect(
    sel_rect: QRect,
    widget_size: Tuple[int, int],
    pixmap_size: Tuple[int, int],
) -> QRect:
    """按画布与抓取像素图的真实宽高比换算物理裁剪矩形，抗多屏非整数 DPI（125%/150%）偏差并防越界。"""
    ww = max(1, int(widget_size[0]))
    wh = max(1, int(widget_size[1]))
    pw = max(1, int(pixmap_size[0]))
    ph = max(1, int(pixmap_size[1]))
    sx = pw / ww
    sy = ph / wh
    left = int(round(sel_rect.left() * sx))
    top = int(round(sel_rect.top() * sy))
    right = int(round((sel_rect.left() + sel_rect.width()) * sx))
    bottom = int(round((sel_rect.top() + sel_rect.height()) * sy))
    raw = QRect(left, top, max(1, right - left), max(1, bottom - top))
    return raw.intersected(QRect(0, 0, pw, ph))


class RegionCaptureOverlay(QWidget):
    """
    全屏无边框冻结框选截屏器：
    - 按下瞬间抓取鼠标所在显示器的原生高清截图并冻结画面；
    - 暗黑半透明遮罩 + 选区原画高亮 + 克制蓝色选框 + 实时物理像素尺寸角标；
    - 松手自动裁剪保存为 PNG 并发出 captured(file_path, global_anchor_point)；
    - 右键或 Esc 立刻取消。
    """

    captured = pyqtSignal(str, QPoint)
    cancelled = pyqtSignal()
    capture_warning = pyqtSignal(str)

    def __init__(
        self,
        screenshot_dir: Path,
        lang: str = "zh",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.screenshot_dir = screenshot_dir
        self._lang = "en" if lang == "en" else "zh"
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self._dragging = False
        self._screen_geo = QRect()
        self._full_pixmap = QPixmap()
        self._dpr = 1.0

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)

    def start_capture(self) -> None:
        cursor_pos = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor_pos) or QGuiApplication.primaryScreen()
        if screen is None:
            self.cancelled.emit()
            return

        self._screen_geo = screen.geometry()
        self._full_pixmap = screen.grabWindow(0)
        self._dpr = float(self._full_pixmap.devicePixelRatio() or screen.devicePixelRatio() or 1.0)
        self._origin = None
        self._current = None
        self._dragging = False

        # 先绑定目标屏幕句柄再定位，彻底消除主副屏异 DPI 下的遮罩错位与半屏偏移
        self.winId()
        wh = self.windowHandle()
        if wh is not None and wh.screen() is not screen:
            wh.setScreen(screen)
        self.setGeometry(self._screen_geo)
        self.show()
        if self.geometry() != self._screen_geo:
            self.setGeometry(self._screen_geo)
        self.raise_()
        self.activateWindow()
        self.update()

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized().intersected(self.rect())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.drawPixmap(self.rect(), self._full_pixmap)

        # 暗色半透明蒙层
        dim = QColor(10, 12, 16, 145)
        sel = self._selection_rect()

        if sel.isNull() or sel.width() < 2 or sel.height() < 2:
            painter.fillRect(self.rect(), dim)
            self._draw_hint_banner(painter)
            return

        # 四周画暗色遮罩，选区内部透出原始高清画面
        r = self.rect()
        painter.fillRect(QRect(r.left(), r.top(), r.width(), sel.top()), dim)
        painter.fillRect(QRect(r.left(), sel.bottom() + 1, r.width(), r.bottom() - sel.bottom()), dim)
        painter.fillRect(QRect(r.left(), sel.top(), sel.left(), sel.height()), dim)
        painter.fillRect(QRect(sel.right() + 1, sel.top(), r.right() - sel.right(), sel.height()), dim)

        # 选区克制亮蓝描边
        pen = QPen(QColor("#3B82F6"), 2)
        painter.setPen(pen)
        painter.drawRect(sel)

        # 实时物理像素尺寸角标（按真实抓取像素图比例计算，抗 125%/150% 非整数缩放偏差）
        phys_preview = compute_physical_crop_rect(
            sel,
            (self.width(), self.height()),
            (self._full_pixmap.width(), self._full_pixmap.height()),
        )
        phys_w = phys_preview.width()
        phys_h = phys_preview.height()
        badge_text = f"{phys_w} × {phys_h}"
        font = QFont("Segoe UI", 9)
        font.setBold(True)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(badge_text) + 14
        th = fm.height() + 8
        bx = sel.left()
        by = sel.top() - th - 6
        if by < 8:
            by = sel.top() + 8
        if bx + tw > r.right() - 8:
            bx = r.right() - tw - 8

        badge_rect = QRect(bx, by, tw, th)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(22, 24, 29, 225))
        painter.drawRoundedRect(badge_rect, 6, 6)
        painter.setPen(QColor("#E6E8EE"))
        painter.drawText(badge_rect, Qt.AlignCenter, badge_text)

    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "zh"

    def _draw_hint_banner(self, painter: QPainter) -> None:
        from i18n import t

        text = t("capture_hint", self._lang)
        font = QFont("Segoe UI" if self._lang == "en" else "Microsoft YaHei UI", 10)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(text) + 28
        th = fm.height() + 16
        rect = QRect((self.width() - tw) // 2, 28, tw, th)
        painter.setPen(QPen(QColor("#2E323C"), 1))
        painter.setBrush(QColor(22, 24, 29, 230))
        painter.drawRoundedRect(rect, 8, 8)
        painter.setPen(QColor("#E6E8EE"))
        painter.drawText(rect, Qt.AlignCenter, text)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.RightButton:
            self._cancel()
            return
        if event.button() == Qt.LeftButton:
            self._origin = event.pos()
            self._current = event.pos()
            self._dragging = True
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._current = event.pos()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or not self._dragging:
            return
        self._dragging = False
        self._current = event.pos()
        sel = self._selection_rect()
        self.hide()

        if sel.width() < 12 or sel.height() < 12:
            self.cancelled.emit()
            return

        # 按真实抓取像素图与窗口逻辑尺寸比例精准裁剪高清截图并夹紧边界
        phys_rect = compute_physical_crop_rect(
            sel,
            (self.width(), self.height()),
            (self._full_pixmap.width(), self._full_pixmap.height()),
        )
        cropped = self._full_pixmap.copy(phys_rect)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        filename = f"quickask_{ts}.png"
        out_path = self._save_screenshot_with_fallback(cropped, filename)
        if out_path is None:
            from i18n import t
            self.capture_warning.emit(t("capture_fail_warn", self._lang))
            self.cancelled.emit()
            return

        anchor = self._screen_geo.topLeft() + sel.bottomRight()
        self.captured.emit(str(out_path), anchor)

    def _save_screenshot_with_fallback(self, pixmap: QPixmap, filename: str) -> Optional[Path]:
        """优先保存到配置目录；若盘符不存在或权限不足，自动降级到系统临时目录并提示用户。"""
        from i18n import t

        try:
            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            primary = self.screenshot_dir / filename
            if pixmap.save(str(primary), "PNG"):
                return primary
        except OSError:
            pass

        fallback_dir = Path(tempfile.gettempdir()) / "QuickAsk"
        try:
            fallback_dir.mkdir(parents=True, exist_ok=True)
            fallback = fallback_dir / filename
            if pixmap.save(str(fallback), "PNG"):
                self.capture_warning.emit(t("capture_fallback_warn", self._lang))
                return fallback
        except OSError:
            pass
        return None

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self._cancel()
            return
        super().keyPressEvent(event)

    def _cancel(self) -> None:
        self._dragging = False
        self.hide()
        self.cancelled.emit()
