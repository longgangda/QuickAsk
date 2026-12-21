# -*- coding: utf-8 -*-
"""
无损划词捕获、前台来源窗口识别与高 DPI 透明框选截屏模块。
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from datetime import datetime
import os
if os.name == "nt":
    from ctypes import wintypes
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import List, Optional, Tuple

from PyQt6.QtCore import QMimeData, QPoint, QPointF, QRect, QRectF, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QApplication, QWidget

from window_snap import DRAG_THRESHOLD, pick_hover_target_rect, snapshot_windows_on_screen

from ui_corners import nested_radius, smooth_rect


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
    VK_SHIFT = 0x10
    VK_CONTROL = 0x11
    VK_MENU = 0x12
    VK_LSHIFT = 0xA0
    VK_RSHIFT = 0xA1
    VK_LCONTROL = 0xA2
    VK_RCONTROL = 0xA3
    VK_LMENU = 0xA4
    VK_RMENU = 0xA5
    VK_LWIN = 0x5B
    VK_RWIN = 0x5C
    VK_C = 0x43
    VK_Q = 0x51
    VK_MENU_MASK_DUMMY = 0xE8  # Windows 未分配虚拟键码，用于阻止单独释放 Alt 激活前台菜单栏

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


def _get_macos_foreground_window_info() -> ForegroundWindowInfo:
    """macOS 下通过内置 osascript 读取当前前台应用名与窗口标题（无权限或超时时安全返回空）。"""
    script = (
        'tell application "System Events"\n'
        '  set p to first application process whose frontmost is true\n'
        '  set appName to name of p\n'
        '  set winTitle to ""\n'
        '  try\n'
        '    set winTitle to name of front window of p\n'
        '  end try\n'
        '  return appName & linefeed & winTitle\n'
        'end tell'
    )
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=0.35,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            lines = proc.stdout.splitlines()
            app_name = lines[0].strip() if lines else ""
            title = lines[1].strip() if len(lines) > 1 else ""
            return ForegroundWindowInfo(hwnd=0, title=title, process_name=app_name)
    except Exception:
        pass
    return ForegroundWindowInfo(0, "", "")


def _get_linux_foreground_window_info() -> ForegroundWindowInfo:
    """Linux X11 下若存在 xdotool 则读取当前活跃窗口标题，否则优雅降级返回空。"""
    xdotool = shutil.which("xdotool")
    if not xdotool:
        return ForegroundWindowInfo(0, "", "")
    try:
        proc = subprocess.run(
            [xdotool, "getactivewindow", "getwindowname"],
            capture_output=True,
            text=True,
            timeout=0.3,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return ForegroundWindowInfo(hwnd=0, title=proc.stdout.strip(), process_name="")
    except Exception:
        pass
    return ForegroundWindowInfo(0, "", "")


def get_foreground_window_info() -> ForegroundWindowInfo:
    """获取当前前台窗口的句柄、标题与进程名，作为隐式上下文（支持 Windows / macOS / Linux）。"""
    if os.name != "nt":
        if sys.platform == "darwin":
            return _get_macos_foreground_window_info()
        return _get_linux_foreground_window_info()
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
    """在模拟 Ctrl+C 前释放用户可能尚未松开的左右修饰键与热键主键，并抑制 Alt 抬起触发菜单栏。"""
    if os.name != "nt":
        return
    release: list[Tuple[int, int]] = []
    alt_down = any(
        _user32.GetAsyncKeyState(vk) & 0x8000
        for vk in (VK_LMENU, VK_RMENU, VK_MENU)
    )
    if alt_down:
        # 发送无害未分配虚键打断系统“单按 Alt 抬起 -> 激活菜单栏”状态机
        release.append((VK_MENU_MASK_DUMMY, 0))
        release.append((VK_MENU_MASK_DUMMY, KEYEVENTF_KEYUP))

    vks: list[int] = []
    if extra_vk:
        vks.append(extra_vk)
    for vk in (
        VK_LMENU,
        VK_RMENU,
        VK_MENU,
        VK_LSHIFT,
        VK_RSHIFT,
        VK_SHIFT,
        VK_LCONTROL,
        VK_RCONTROL,
        VK_CONTROL,
        VK_LWIN,
        VK_RWIN,
    ):
        if vk not in vks:
            vks.append(vk)

    for vk in vks:
        if _user32.GetAsyncKeyState(vk) & 0x8000:
            release.append((vk, KEYEVENTF_KEYUP))
    if release:
        _send_key_events(release)
        time.sleep(0.025)


def _send_posix_copy_shortcut() -> bool:
    """macOS/Linux 下尝试模拟 Cmd+C / Ctrl+C，失败或缺少系统工具时返回 False。"""
    try:
        if sys.platform == "darwin":
            proc = subprocess.run(
                ["osascript", "-e", 'tell application "System Events" to keystroke "c" using command down'],
                capture_output=True,
                text=True,
                timeout=0.4,
                check=False,
            )
            return proc.returncode == 0
        xdotool = shutil.which("xdotool")
        if xdotool:
            proc = subprocess.run(
                [xdotool, "key", "--clearmodifiers", "ctrl+c"],
                capture_output=True,
                text=True,
                timeout=0.4,
                check=False,
            )
            return proc.returncode == 0
    except Exception:
        pass
    return False


def capture_selected_text_lossless(wait_ms: int = 130, hotkey_vk: int = 0) -> str:
    """
    无损抓取当前选中文字（支持 Windows / macOS / Linux）：
    1. 记录剪贴板变化标记并备份原纯文本/富文本/文件(含 DropEffect)/图片；
    2. 模拟发送 Ctrl+C（macOS 为 Cmd+C）；
    3. 仅当剪贴板确实更新时才认定抓到了新选中文字，避免误读历史剪贴板；
    4. 抓完后立即还原用户原有剪贴板。
    """
    app = QApplication.instance()
    if app is None:
        return ""

    clipboard = app.clipboard()
    mime = clipboard.mimeData()
    had_text = mime.hasText() if mime else False
    had_image = mime.hasImage() if mime else False
    old_text = clipboard.text() if had_text else None
    old_image = clipboard.image() if had_image else None

    # 克隆安全剪贴板格式（含图文混合中的图片、HTML、文件路径列表与资源管理器 Preferred DropEffect）
    backup_mime: Optional[QMimeData] = None
    if mime is not None:
        safe_formats = ("text/plain", "text/html", "text/uri-list")
        cloned = QMimeData()
        copied_any = False
        for fmt in safe_formats:
            if mime.hasFormat(fmt):
                cloned.setData(fmt, mime.data(fmt))
                copied_any = True
        for fmt in mime.formats():
            if fmt in safe_formats:
                continue
            if "dropeffect" in fmt.lower():
                raw = mime.data(fmt)
                if not raw.isEmpty():
                    cloned.setData(fmt, raw)
                    copied_any = True
        if had_image and old_image is not None and not old_image.isNull():
            cloned.setImageData(old_image)
            copied_any = True
        if copied_any:
            backup_mime = cloned

    seq_changed = False
    if os.name == "nt":
        seq_before = int(_user32.GetClipboardSequenceNumber())
        _release_hotkey_modifiers(hotkey_vk or VK_Q)
        _send_key_events([
            (VK_CONTROL, 0),
            (VK_C, 0),
            (VK_C, KEYEVENTF_KEYUP),
            (VK_CONTROL, KEYEVENTF_KEYUP),
        ])
        deadline = time.monotonic() + max(0.06, wait_ms / 1000.0)
        while time.monotonic() < deadline:
            app.processEvents()
            if int(_user32.GetClipboardSequenceNumber()) != seq_before:
                seq_changed = True
                break
            time.sleep(0.012)
    else:
        changed_flag = [False]

        def _on_clip_changed() -> None:
            changed_flag[0] = True

        clipboard.dataChanged.connect(_on_clip_changed)
        try:
            if not _send_posix_copy_shortcut():
                return ""
            deadline = time.monotonic() + max(0.10, wait_ms / 1000.0)
            while time.monotonic() < deadline:
                app.processEvents()
                if changed_flag[0]:
                    seq_changed = True
                    break
                time.sleep(0.015)
        finally:
            try:
                clipboard.dataChanged.disconnect(_on_clip_changed)
            except Exception:
                pass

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


def compute_capture_toolbar_rect(
    sel_rect: QRect,
    screen_rect: QRect,
    bar_size: Tuple[int, int],
    *,
    margin: int = 10,
    gap: int = 10,
) -> QRect:
    """计算截屏选区迷你操作条的安全停靠位置：优先选区下方右对齐，不够时自动翻转至上方或选区内侧。"""
    bw = max(1, int(bar_size[0]))
    bh = max(1, int(bar_size[1]))
    sr = QRect(screen_rect)

    # 水平优先右对齐选区右缘
    x = sel_rect.right() - bw + 1
    min_x = sr.left() + margin
    max_x = max(min_x, sr.right() - bw - margin + 1)
    x = max(min_x, min(x, max_x))

    # 垂直优先停靠选区下方，空间不足则翻转到选区上方，再不足则内嵌到选区底缘内侧
    below_y = sel_rect.bottom() + gap + 1
    above_y = sel_rect.top() - bh - gap
    if below_y + bh + margin <= sr.bottom() + 1:
        y = below_y
    elif above_y >= sr.top() + margin:
        y = above_y
    else:
        y = sel_rect.bottom() - bh - margin

    min_y = sr.top() + margin
    max_y = max(min_y, sr.bottom() - bh - margin + 1)
    y = max(min_y, min(y, max_y))
    return QRect(int(x), int(y), bw, bh)


def _draw_toolbar_icon(painter: QPainter, kind: str, rect: QRectF, color: QColor) -> None:
    """绘制 14px 抗锯齿线性矢量图标，保证高分屏下纤细锐利。"""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(color, 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    s = min(rect.width(), rect.height()) / 14.0

    def p(x: float, y: float) -> QPointF:
        return QPointF(rect.left() + x * s, rect.top() + y * s)

    if kind == "ask":
        # 四角精致星芒（AI 提问）
        path = QPainterPath()
        path.moveTo(p(7.0, 1.5))
        path.quadTo(p(7.0, 7.0), p(12.5, 7.0))
        path.quadTo(p(7.0, 7.0), p(7.0, 12.5))
        path.quadTo(p(7.0, 7.0), p(1.5, 7.0))
        path.quadTo(p(7.0, 7.0), p(7.0, 1.5))
        painter.drawPath(path)
    elif kind == "pin":
        # 图钉（单图贴屏）
        painter.drawLine(p(4.6, 2.2), p(9.4, 2.2))
        painter.drawLine(p(5.4, 2.2), p(4.5, 7.2))
        painter.drawLine(p(8.6, 2.2), p(9.5, 7.2))
        painter.drawLine(p(3.2, 7.2), p(10.8, 7.2))
        painter.drawLine(p(7.0, 7.2), p(7.0, 12.4))
    elif kind == "board":
        # 参考图拼贴画板
        painter.drawPath(smooth_rect(QRectF(rect.left() + 1.6 * s, rect.top() + 2.0 * s, 4.6 * s, 5.4 * s), 1.2 * s))
        painter.drawPath(smooth_rect(QRectF(rect.left() + 7.8 * s, rect.top() + 2.0 * s, 4.6 * s, 3.6 * s), 1.2 * s))
        painter.drawPath(smooth_rect(QRectF(rect.left() + 1.6 * s, rect.top() + 9.0 * s, 4.6 * s, 3.0 * s), 1.1 * s))
        painter.drawPath(smooth_rect(QRectF(rect.left() + 7.8 * s, rect.top() + 7.2 * s, 4.6 * s, 4.8 * s), 1.2 * s))
    elif kind == "copy":
        # 双层圆角矩形复制
        painter.drawPath(smooth_rect(QRectF(rect.left() + 4.8 * s, rect.top() + 4.6 * s, 7.2 * s, 7.4 * s), 1.5 * s))
        path = QPainterPath()
        path.moveTo(p(4.8, 9.4))
        path.lineTo(p(3.2, 9.4))
        path.quadTo(p(2.0, 9.4), p(2.0, 8.2))
        path.lineTo(p(2.0, 3.2))
        path.quadTo(p(2.0, 2.0), p(3.2, 2.0))
        path.lineTo(p(8.2, 2.0))
        path.quadTo(p(9.4, 2.0), p(9.4, 3.2))
        path.lineTo(p(9.4, 4.6))
        painter.drawPath(path)
    elif kind == "cancel":
        # 细关闭叉号
        painter.drawLine(p(3.4, 3.4), p(10.6, 10.6))
        painter.drawLine(p(10.6, 3.4), p(3.4, 10.6))

    painter.restore()


class RegionCaptureOverlay(QWidget):
    """
    全屏无边框冻结框选截屏器：
    - 按下瞬间抓取鼠标所在显示器的原生高清截图并冻结画面；
    - 暗黑半透明遮罩 + 选区原画高亮 + 克制蓝色选框 + 实时物理像素尺寸角标；
    - 松手锁定选区并弹出迷你操作条（问 AI / 贴屏 / 画板 / 复制 / 取消），
      支持选区拖动微调、Enter 或双击默认问 AI、右键或 Esc 立即取消。
    """

    captured = pyqtSignal(str, QPoint)
    captured_action = pyqtSignal(str, str, QPoint)
    copied = pyqtSignal()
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
        self._selection_locked = False
        self._moving_selection = False
        self._resizing_edge = ""
        self._reselecting = False
        self._move_anchor_pos = QPoint()
        self._move_origin_rect = QRect()
        self._default_action = "ask"
        self._toolbar_rect = QRect()
        self._toolbar_buttons: List[Tuple[str, QRect, str]] = []
        self._hover_action: str = ""
        self._pressed_toolbar_action: str = ""
        self._tb_pill_rect = QRectF()
        self._tb_pill_opacity = 0.0
        self._tb_pill_danger = 0.0
        self._tb_anim_timer = QTimer(self)
        self._tb_anim_timer.setInterval(16)
        self._tb_anim_timer.timeout.connect(self._step_toolbar_anim)
        self._screen_geo = QRect()
        self._snap_windows = []
        self._preview = QRect()
        self._full_pixmap = QPixmap()
        self._dpr = 1.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

    def start_capture(self, *, default_action: str = "ask") -> None:
        self._default_action = "board" if default_action == "board" else "ask"
        cursor_pos = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor_pos) or QGuiApplication.primaryScreen()
        if screen is None:
            self.cancelled.emit()
            return

        self._screen_geo = screen.geometry()
        self._full_pixmap = screen.grabWindow(0)
        if self._full_pixmap.isNull() or self._full_pixmap.width() <= 0 or self._full_pixmap.height() <= 0:
            self._reset_selection_state()
            self.hide()
            warn_msg = (
                "抓屏失败：未能获取当前屏幕画面，请重试。"
                if self._lang == "zh"
                else "Screen capture failed: unable to grab display frame."
            )
            self.capture_warning.emit(warn_msg)
            self.cancelled.emit()
            return
        self._dpr = float(self._full_pixmap.devicePixelRatio() or screen.devicePixelRatio() or 1.0)
        self._reset_selection_state()

        # 先绑定目标屏幕句柄再定位，彻底消除主副屏异 DPI 下的遮罩错位与半屏偏移
        self.winId()
        wh = self.windowHandle()
        if wh is not None and wh.screen() is not screen:
            wh.setScreen(screen)
        self.setGeometry(self._screen_geo)
        self._snap_windows = snapshot_windows_on_screen(
            screen.name(), (self.width(), self.height()), exclude_hwnd=int(self.winId()))
        self._preview = self._snap_target(cursor_pos - self._screen_geo.topLeft())
        self.show()
        if self.geometry() != self._screen_geo:
            self.setGeometry(self._screen_geo)
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self.update()

    def _snap_target(self, pos):
        if sys.platform != "win32":
            return QRect()
        return pick_hover_target_rect(pos, self._snap_windows, self.rect())[0]

    def _reset_selection_state(self) -> None:
        self._origin = None
        self._current = None
        self._dragging = False
        self._selection_locked = False
        self._moving_selection = False
        self._resizing_edge = ""
        self._reselecting = False
        self._toolbar_rect = QRect()
        self._toolbar_buttons = []
        self._hover_action = ""
        self._pressed_toolbar_action = ""
        self._tb_pill_rect = QRectF()
        self._tb_pill_opacity = 0.0
        self._tb_pill_danger = 0.0
        self._tb_anim_timer.stop()
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _detect_selection_edge(self, pos: QPoint, sel: QRect) -> str:
        """检测光标是否位于锁定选区的四边或四角微调热区内（小选区自动收缩热区，保留中心拖动区）。"""
        if sel.isNull() or sel.width() < 12 or sel.height() < 12:
            return ""
        tol = min(8, max(3, min(sel.width(), sel.height()) // 4))
        outer = sel.adjusted(-tol, -tol, tol, tol)
        if not outer.contains(pos):
            return ""
        near_l = abs(pos.x() - sel.left()) <= tol
        near_r = abs(pos.x() - sel.right()) <= tol
        near_t = abs(pos.y() - sel.top()) <= tol
        near_b = abs(pos.y() - sel.bottom()) <= tol
        if near_t and near_l:
            return "tl"
        if near_t and near_r:
            return "tr"
        if near_b and near_l:
            return "bl"
        if near_b and near_r:
            return "br"
        if near_l:
            return "l"
        if near_r:
            return "r"
        if near_t:
            return "t"
        if near_b:
            return "b"
        return ""

    @staticmethod
    def _edge_cursor(edge: str):
        return {
            "tl": Qt.CursorShape.SizeFDiagCursor,
            "br": Qt.CursorShape.SizeFDiagCursor,
            "tr": Qt.CursorShape.SizeBDiagCursor,
            "bl": Qt.CursorShape.SizeBDiagCursor,
            "l": Qt.CursorShape.SizeHorCursor,
            "r": Qt.CursorShape.SizeHorCursor,
            "t": Qt.CursorShape.SizeVerCursor,
            "b": Qt.CursorShape.SizeVerCursor,
        }.get(edge, Qt.CursorShape.ArrowCursor)

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized().intersected(self.rect())

    def _layout_toolbar(self, sel: QRect) -> None:
        """根据当前语言文本测量操作条尺寸与各按钮点击热区。"""
        from i18n import t

        if not self._selection_locked or sel.isNull() or sel.width() < 12 or sel.height() < 12:
            self._toolbar_rect = QRect()
            self._toolbar_buttons = []
            return

        font = QFont("Segoe UI" if self._lang == "en" else "Microsoft YaHei UI", 9)
        font.setWeight(QFont.Weight.Medium)
        fm = QFontMetrics(font)

        pad_x = 6
        pad_y = 3
        btn_h = 28
        gap = 2
        sep_w = 7
        icon_w = 13
        icon_text_gap = 5

        specs = [
            ("ask", t("capture_action_ask", self._lang)),
            ("pin", t("capture_action_pin", self._lang)),
            ("board", t("capture_action_board", self._lang)),
            ("copy", t("capture_action_copy", self._lang)),
            ("cancel", ""),
        ]
        hint_keys = {"pin": "T", "board": "B", "copy": "C"}
        key_font = QFont("Consolas", 7)
        key_font.setStyleHint(QFont.StyleHint.Monospace)
        fm_key = QFontMetrics(key_font)

        widths: List[int] = []
        for action, label in specs:
            if action == "cancel":
                widths.append(26)
            else:
                tw = fm.horizontalAdvance(label)
                hk = hint_keys.get(action, "")
                kw = (4 + fm_key.horizontalAdvance(hk)) if hk else 0
                widths.append(10 + icon_w + icon_text_gap + tw + kw + 10)

        total_w = pad_x * 2 + sum(widths) + gap * (len(specs) - 1) + sep_w
        total_h = pad_y * 2 + btn_h

        bar_rect = compute_capture_toolbar_rect(sel, self.rect(), (total_w, total_h), margin=8, gap=8)
        self._toolbar_rect = bar_rect

        buttons: List[Tuple[str, QRect, str]] = []
        x = bar_rect.left() + pad_x
        y = bar_rect.top() + pad_y
        for (action, label), bw in zip(specs, widths):
            if action == "cancel":
                x += sep_w
            buttons.append((action, QRect(x, y, bw, btn_h), label))
            x += bw + gap
        self._toolbar_buttons = buttons

    def _hit_toolbar_action(self, pos: QPoint) -> str:
        if not self._selection_locked or not self._toolbar_rect.contains(pos):
            return ""
        for action, rect, _label in self._toolbar_buttons:
            if rect.contains(pos):
                return action
        return ""

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.drawPixmap(self.rect(), self._full_pixmap)

        # 暗色半透明蒙层
        dim = QColor(10, 12, 16, 145)
        sel = self._selection_rect()

        preview = not self._dragging and not self._selection_locked
        if preview:
            sel = self._preview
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

        # 选区极细冷白发丝框 + 暗影外廓（深浅桌面下均锐利清晰）
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 120), 2.5))
        painter.drawRect(sel)
        painter.setPen(QPen(QColor(244, 247, 252, 235), 1.3))
        painter.drawRect(sel)

        # 选区锁定后绘制四角极简 L 型取景折角，利落不显老气
        if self._selection_locked:
            arm = min(9, max(4, min(sel.width(), sel.height()) // 6))
            corner_pen = QPen(QColor("#FFFFFF"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(corner_pen)
            L, T, R, B = sel.left(), sel.top(), sel.right(), sel.bottom()
            painter.drawLine(L, T, L + arm, T)
            painter.drawLine(L, T, L, T + arm)
            painter.drawLine(R, T, R - arm, T)
            painter.drawLine(R, T, R, T + arm)
            painter.drawLine(L, B, L + arm, B)
            painter.drawLine(L, B, L, B - arm)
            painter.drawLine(R, B, R - arm, B)
            painter.drawLine(R, B, R, B - arm)

        # 先确定是否绘制工具条及其区域（拉边/拖动选区期间自动隐藏，且供尺寸角标避让）
        show_toolbar = self._selection_locked and not self._resizing_edge and not self._moving_selection
        if show_toolbar:
            self._layout_toolbar(sel)
        else:
            self._toolbar_rect = QRect()
            self._toolbar_buttons = []

        # 实时物理像素尺寸角标（等宽数字，紧凑贴合，并与上方工具条自动避让）
        phys_preview = compute_physical_crop_rect(
            sel,
            (self.width(), self.height()),
            (self._full_pixmap.width(), self._full_pixmap.height()),
        )
        phys_w = phys_preview.width()
        phys_h = phys_preview.height()
        badge_text = f"{phys_w} × {phys_h}"
        font = QFont("Consolas", 8)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(badge_text) + 12
        th = fm.height() + 6
        bx = max(8, min(sel.left(), r.right() - tw - 8))
        by = sel.top() - th - 6
        if by < 8:
            by = sel.top() + 8
        badge_rect = QRect(bx, by, tw, th)

        if show_toolbar and not self._toolbar_rect.isNull() and badge_rect.intersects(self._toolbar_rect):
            tb = self._toolbar_rect
            candidates: List[QRect] = []
            # 1. 选区内部左上角（空间足够时最自然）
            if sel.width() >= tw + 12 and sel.height() >= th + 12:
                candidates.append(QRect(sel.left() + 6, sel.top() + 6, tw, th))
            # 2. 工具条正上方
            if tb.top() - th - 6 >= 8:
                candidates.append(QRect(bx, tb.top() - th - 6, tw, th))
            # 3. 选区下方左对齐
            if sel.bottom() + 6 + th <= r.bottom() - 8:
                candidates.append(QRect(bx, sel.bottom() + 6, tw, th))
            # 4. 工具条左侧或右侧
            if tb.left() - tw - 6 >= 8:
                candidates.append(QRect(tb.left() - tw - 6, tb.top() + (tb.height() - th) // 2, tw, th))
            if tb.right() + 6 + tw <= r.right() - 8:
                candidates.append(QRect(tb.right() + 6, tb.top() + (tb.height() - th) // 2, tw, th))
            for cand in candidates:
                if r.contains(cand) and not cand.intersects(tb):
                    badge_rect = cand
                    break

        painter.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
        painter.setBrush(QColor(18, 20, 26, 232))
        painter.drawPath(smooth_rect(badge_rect, 5))
        painter.setPen(QColor("#E2E8F0"))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)

        # 选区锁定且非拖拽调整中绘制紧凑浮岛操作条
        if show_toolbar:
            self._draw_toolbar(painter)
        elif preview:
            self._draw_hint_banner(painter)

    def _draw_toolbar(self, painter: QPainter) -> None:
        if self._toolbar_rect.isNull() or not self._toolbar_buttons:
            return

        bar = QRectF(self._toolbar_rect)
        radius = 9.0
        # 柔和偏移投影
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, y_off, alpha in ((7.0, 4.0, 22), (3.0, 2.0, 40)):
            painter.setBrush(QColor(4, 6, 12, alpha))
            painter.drawPath(smooth_rect(
                bar.adjusted(-spread, -spread + y_off, spread, spread + y_off),
                radius + spread,
            ))

        # 深墨黑浮岛主体 + 极淡顶光层次 + 1px 发丝边框
        painter.setBrush(QColor(20, 22, 28, 246))
        painter.drawPath(smooth_rect(bar, radius))
        sheen = QLinearGradient(bar.topLeft(), bar.bottomLeft())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 11))
        sheen.setColorAt(0.35, QColor(255, 255, 255, 2))
        sheen.setColorAt(1.0, QColor(0, 0, 0, 14))
        painter.setBrush(QBrush(sheen))
        painter.drawPath(smooth_rect(bar, radius))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        painter.drawPath(smooth_rect(bar.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5))

        font = QFont("Segoe UI" if self._lang == "en" else "Microsoft YaHei UI", 9)
        font.setWeight(QFont.Weight.Medium)
        fm_lbl = QFontMetrics(font)
        key_font = QFont("Consolas", 7)
        key_font.setStyleHint(QFont.StyleHint.Monospace)
        hint_keys = {"pin": "T", "board": "B", "copy": "C"}
        painter.setFont(font)

        # 先画主动作冰白按钮底板 + 分隔线，再画平滑滑行悬停高亮胶囊（仅亮当前那颗）
        for action, rect, _label in self._toolbar_buttons:
            rf = QRectF(rect)
            if action == "cancel":
                sep_x = rf.left() - 4.0
                painter.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
                painter.drawLine(QPointF(sep_x, rf.top() + 5.0), QPointF(sep_x, rf.bottom() - 5.0))
            if action == self._default_action:
                hovered = action == self._hover_action
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#FFFFFF") if hovered else QColor("#F1F5F9"))
                painter.drawPath(smooth_rect(rf, nested_radius(radius, rf.top() - bar.top())))

        if self._tb_pill_opacity > 0.01 and not self._tb_pill_rect.isNull():
            d = max(0.0, min(1.0, self._tb_pill_danger))
            rr = round(255 + (244 - 255) * d)
            gg = round(255 + (63 - 255) * d)
            bb = round(255 + (94 - 255) * d)
            aa = round((24 + (54 - 24) * d) * self._tb_pill_opacity)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(rr, gg, bb, aa))
            painter.drawPath(smooth_rect(self._tb_pill_rect, nested_radius(radius, self._tb_pill_rect.top() - bar.top())))

        for action, rect, label in self._toolbar_buttons:
            rf = QRectF(rect)
            hovered = action == self._hover_action
            pressed = action == self._pressed_toolbar_action
            is_primary = action == self._default_action

            if is_primary:
                fg = QColor("#0F1117")
            elif action == "cancel":
                fg = QColor("#FDA4AF") if hovered else QColor("#B4BECE")
            else:
                fg = QColor("#FFFFFF") if hovered else QColor("#CBD3E1")

            painter.save()
            if pressed:
                cx, cy = rf.center().x(), rf.center().y()
                painter.translate(cx, cy)
                painter.scale(0.96, 0.96)
                painter.translate(-cx, -cy)

            if action == "cancel":
                icon_rect = QRectF(rf.center().x() - 6.0, rf.center().y() - 6.0, 12.0, 12.0)
                _draw_toolbar_icon(painter, action, icon_rect, fg)
            else:
                icon_rect = QRectF(rf.left() + 10.0, rf.center().y() - 6.5, 13.0, 13.0)
                _draw_toolbar_icon(painter, action, icon_rect, fg)
                lbl_w = float(fm_lbl.horizontalAdvance(label))
                text_rect = QRectF(icon_rect.right() + 5.0, rf.top(), lbl_w + 2.0, rf.height())
                if is_primary:
                    bold_font = QFont(font)
                    bold_font.setWeight(QFont.Weight.DemiBold)
                    painter.setFont(bold_font)
                else:
                    painter.setFont(font)
                painter.setPen(fg)
                painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

                hk = hint_keys.get(action, "")
                if hk:
                    painter.setFont(key_font)
                    key_col = QColor(15, 17, 23, 125) if is_primary else QColor(203, 211, 225, 118)
                    painter.setPen(key_col)
                    key_rect = QRectF(text_rect.right() + 2.0, rf.top() + 0.5, rf.right() - text_rect.right() - 8.0, rf.height())
                    painter.drawText(key_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, hk)
            painter.restore()

    def _update_toolbar_region(self) -> None:
        if not self._toolbar_rect.isNull():
            self.update(self._toolbar_rect.adjusted(-12, -12, 12, 12))
        else:
            self.update()

    def _step_toolbar_anim(self) -> None:
        active = False
        target_rf: Optional[QRectF] = None
        if self._hover_action and self._hover_action != self._default_action:
            for act, rect, _ in self._toolbar_buttons:
                if act == self._hover_action:
                    target_rf = QRectF(rect)
                    break
        target_op = 1.0 if target_rf is not None else 0.0
        target_danger = 1.0 if self._hover_action == "cancel" else 0.0

        if target_rf is not None:
            if self._tb_pill_rect.isNull() or self._tb_pill_opacity < 0.04:
                self._tb_pill_rect = QRectF(target_rf)
            else:
                nx = self._tb_pill_rect.x() + (target_rf.x() - self._tb_pill_rect.x()) * 0.34
                ny = self._tb_pill_rect.y() + (target_rf.y() - self._tb_pill_rect.y()) * 0.34
                nw = self._tb_pill_rect.width() + (target_rf.width() - self._tb_pill_rect.width()) * 0.34
                nh = self._tb_pill_rect.height() + (target_rf.height() - self._tb_pill_rect.height()) * 0.34
                if abs(nx - target_rf.x()) > 0.2 or abs(nw - target_rf.width()) > 0.2:
                    self._tb_pill_rect = QRectF(nx, ny, nw, nh)
                    active = True
                else:
                    self._tb_pill_rect = QRectF(target_rf)

        if abs(self._tb_pill_opacity - target_op) > 0.01:
            self._tb_pill_opacity += (target_op - self._tb_pill_opacity) * 0.28
            active = True
        else:
            self._tb_pill_opacity = target_op

        if abs(self._tb_pill_danger - target_danger) > 0.01:
            self._tb_pill_danger += (target_danger - self._tb_pill_danger) * 0.28
            active = True
        else:
            self._tb_pill_danger = target_danger

        self._update_toolbar_region()
        if not active:
            self._tb_anim_timer.stop()

    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "zh"

    def _draw_hint_banner(self, painter: QPainter) -> None:
        from i18n import t

        text = t("capture_hint", self._lang)
        if sys.platform == "win32":
            text = ("Click a window · Drag to select · Space for full screen · Esc to cancel"
                    if self._lang == "en" else "单击选窗口 · 拖动框选 · 空格选全屏 · Esc 取消")
        font = QFont("Segoe UI" if self._lang == "en" else "Microsoft YaHei UI", 10)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(text) + 28
        th = fm.height() + 16
        rect = QRect((self.width() - tw) // 2, 28, tw, th)
        painter.setPen(QPen(QColor("#2E323C"), 1))
        painter.setBrush(QColor(22, 24, 29, 230))
        painter.drawPath(smooth_rect(rect, 8))
        painter.setPen(QColor("#E6E8EE"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _crop_current_selection(self) -> Optional[QPixmap]:
        if self._full_pixmap.isNull() or self._full_pixmap.width() <= 0 or self._full_pixmap.height() <= 0:
            return None
        sel = self._selection_rect()
        if sel.isNull() or sel.width() < 12 or sel.height() < 12:
            return None
        phys_rect = compute_physical_crop_rect(
            sel,
            (self.width(), self.height()),
            (self._full_pixmap.width(), self._full_pixmap.height()),
        )
        cropped = self._full_pixmap.copy(phys_rect)
        if cropped.isNull() or cropped.width() <= 0 or cropped.height() <= 0:
            return None
        return cropped

    def _commit_action(self, action: str) -> None:
        """执行选区确认动作：ask / pin / board / copy / cancel。"""
        if action == "cancel":
            self._cancel()
            return

        sel = self._selection_rect()
        cropped = self._crop_current_selection()
        if cropped is None:
            self._cancel()
            return

        anchor = self._screen_geo.topLeft() + sel.bottomRight()
        if action == "copy":
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setPixmap(cropped)
            self._reset_selection_state()
            self.hide()
            self.copied.emit()
            return

        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        filename = f"quickask_{ts}.png"
        out_path = self._save_screenshot_with_fallback(cropped, filename)
        self._reset_selection_state()
        self.hide()
        if out_path is None:
            from i18n import t

            self.capture_warning.emit(t("capture_fail_warn", self._lang))
            self.cancelled.emit()
            return

        if action == "ask":
            self.captured.emit(str(out_path), anchor)
        self.captured_action.emit(action, str(out_path), anchor)

    def _refresh_locked_hover_and_cursor(self, pos: QPoint) -> None:
        if not self._selection_locked:
            self._hover_action = ""
            self.setCursor(Qt.CursorShape.CrossCursor)
            return
        hit = self._hit_toolbar_action(pos)
        if hit != self._hover_action:
            self._hover_action = hit
        if hit:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif self._toolbar_rect.contains(pos):
            self.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            sel = self._selection_rect()
            edge = self._detect_selection_edge(pos, sel)
            if edge:
                self.setCursor(self._edge_cursor(edge))
            elif sel.contains(pos):
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.setCursor(Qt.CursorShape.CrossCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return

        pos = event.position().toPoint()
        if self._selection_locked:
            # 只要点击落在操作条区域内即拦截：命中按钮仅记录按下态，松手仍在同按钮内才执行（支持拖离取消）
            if self._toolbar_rect.contains(pos):
                hit = self._hit_toolbar_action(pos)
                self._pressed_toolbar_action = hit
                if hit:
                    self._hover_action = hit
                    self._update_toolbar_region()
                return
            self._pressed_toolbar_action = ""
            sel = self._selection_rect()
            edge = self._detect_selection_edge(pos, sel)
            if edge:
                self._resizing_edge = edge
                self._move_anchor_pos = pos
                self._move_origin_rect = QRect(sel)
                self._toolbar_rect = QRect()
                self._toolbar_buttons = []
                self._hover_action = ""
                self.setCursor(self._edge_cursor(edge))
                self.update()
                return
            if sel.contains(pos):
                # 选区内部拖动微调位置
                self._moving_selection = True
                self._move_anchor_pos = pos
                self._move_origin_rect = QRect(sel)
                self._toolbar_rect = QRect()
                self._toolbar_buttons = []
                self._hover_action = ""
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.update()
                return
            # 选区外点击拖拽则进入重新框选态（短点松手仅清除选区回到待框选态，不退出整次截屏）
            self._selection_locked = False
            self._reselecting = True
            self._toolbar_rect = QRect()
            self._toolbar_buttons = []
            self._hover_action = ""

        self._origin = pos
        self._current = pos
        self._dragging = True
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._dragging:
            self._current = pos
            self.update()
            return

        if self._resizing_edge:
            delta = pos - self._move_anchor_pos
            g = QRect(self._move_origin_rect)
            bounds = self.rect()
            min_s = 12
            if "l" in self._resizing_edge:
                g.setLeft(max(bounds.left(), min(g.right() - min_s, g.left() + delta.x())))
            if "r" in self._resizing_edge:
                g.setRight(min(bounds.right(), max(g.left() + min_s, g.right() + delta.x())))
            if "t" in self._resizing_edge:
                g.setTop(max(bounds.top(), min(g.bottom() - min_s, g.top() + delta.y())))
            if "b" in self._resizing_edge:
                g.setBottom(min(bounds.bottom(), max(g.top() + min_s, g.bottom() + delta.y())))
            self._origin = g.topLeft()
            self._current = g.bottomRight()
            self.update()
            return

        if self._moving_selection:
            delta = pos - self._move_anchor_pos
            moved = QRect(self._move_origin_rect)
            moved.translate(delta)
            bounds = self.rect()
            if moved.left() < bounds.left():
                moved.moveLeft(bounds.left())
            if moved.top() < bounds.top():
                moved.moveTop(bounds.top())
            if moved.right() > bounds.right():
                moved.moveRight(bounds.right())
            if moved.bottom() > bounds.bottom():
                moved.moveBottom(bounds.bottom())
            self._origin = moved.topLeft()
            self._current = moved.bottomRight()
            self.update()
            return

        if self._selection_locked:
            prev_hover = self._hover_action
            self._refresh_locked_hover_and_cursor(pos)
            if self._hover_action != prev_hover:
                if not self._tb_anim_timer.isActive():
                    self._tb_anim_timer.start()
                self._update_toolbar_region()
        else:
            target = self._snap_target(pos)
            if target != self._preview:
                self._preview = target
                self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._pressed_toolbar_action:
            pressed = self._pressed_toolbar_action
            self._pressed_toolbar_action = ""
            pos = event.position().toPoint()
            hit = self._hit_toolbar_action(pos)
            if hit == pressed:
                self._commit_action(hit)
            else:
                self._refresh_locked_hover_and_cursor(pos)
                self._update_toolbar_region()
            return
        pos = event.position().toPoint()
        if self._resizing_edge:
            self._resizing_edge = ""
            self._layout_toolbar(self._selection_rect())
            self._refresh_locked_hover_and_cursor(pos)
            self.update()
            return
        if self._moving_selection:
            self._moving_selection = False
            self._layout_toolbar(self._selection_rect())
            self._refresh_locked_hover_and_cursor(pos)
            self.update()
            return
        if not self._dragging:
            return

        self._dragging = False
        self._current = pos
        self._preview = self._snap_target(pos)
        if (self._preview.isValid() and self._origin is not None
                and (pos - self._origin).manhattanLength() < DRAG_THRESHOLD):
            self._origin = self._preview.topLeft()
            self._current = self._preview.bottomRight()
        sel = self._selection_rect()
        if sel.width() < 12 or sel.height() < 12:
            # 短点/极小拖拽仅清除当前选区回到待框选态（右键或 Esc 退出整次截屏）
            self._reset_selection_state()
            self.update()
            return

        # 锁定选区并弹出迷你操作条，等待用户选择动作
        self._reselecting = False
        self._selection_locked = True
        self._layout_toolbar(sel)
        self._refresh_locked_hover_and_cursor(pos)
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._selection_locked:
            pos = event.position().toPoint()
            if self._selection_rect().contains(pos) and not self._toolbar_rect.contains(pos):
                self._commit_action(self._default_action)
                return
        super().mouseDoubleClickEvent(event)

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
        key = event.key()
        if key == Qt.Key.Key_Space and not (self._dragging or self._resizing_edge or self._moving_selection):
            self._origin = self.rect().topLeft()
            self._current = self.rect().bottomRight()
            self._selection_locked = True
            self._reselecting = False
            self._layout_toolbar(self.rect())
            self.update()
            return
        if key == Qt.Key.Key_Escape:
            self._cancel()
            return
        if self._selection_locked:
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._commit_action(self._default_action)
                return
            if key == Qt.Key.Key_A:
                self._commit_action("ask")
                return
            if key == Qt.Key.Key_T:
                self._commit_action("pin")
                return
            if key == Qt.Key.Key_B:
                self._commit_action("board")
                return
            if key == Qt.Key.Key_C:
                self._commit_action("copy")
                return
        super().keyPressEvent(event)

    def _cancel(self) -> None:
        self._reset_selection_state()
        self._full_pixmap = QPixmap()
        self.hide()
        self.cancelled.emit()
