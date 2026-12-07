# -*- coding: utf-8 -*-
"""QuickAsk 单图悬浮贴屏窗（Snipaste 风格）与自绘高定紧凑悬浮菜单模块。

特点：
- 纯 PyQt5 无边框透明悬浮窗，不使用 WM_NCLBUTTONDOWN / HTCAPTION，丝滑非阻塞拖拽；
- 保留原始高分辨率 QPixmap，滚轮无级缩放（15% ~ 500%）始终保持抗锯齿清晰度；
- Ctrl + 滚轮调节窗口不透明度（20% ~ 100%），双击在当前缩放与 100% 原始尺寸间切换；
- 悬停时右上角浮现单一整合式极简微胶囊浮岛（问 AI / 收入画板 / 关闭），离开即恢复 100% 纯净观图；
- 彻底抛弃原生老式 QMenu，采用纯矢量高 DPI 自绘紧凑悬浮菜单（线性图标 + 快捷键标签 + 置顶拨片 + 内联透明度分段胶囊）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import tempfile
from typing import Callable, List, Optional, Sequence, Tuple

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QMimeData,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QUrl,
    pyqtSignal,
)
try:
    from PyQt6 import sip as _qt_sip
except Exception:
    _qt_sip = None
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QDrag,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTransform,
    QWheelEvent,
)
from PyQt6.QtWidgets import QApplication, QFileDialog, QWidget

SHADOW_PAD = 8
MIN_SCALE = 0.15
MAX_SCALE = 5.0
MIN_OPACITY = 0.20
MAX_OPACITY = 1.00

MENU_SHADOW_PAD = 10
MENU_PAD_X = 6
MENU_PAD_Y = 4
MENU_ROW_PAD_X = 8
MENU_ROW_H = 26
MENU_SEP_H = 6
MENU_SEG_ROW_H = 26
TIP_INITIAL_DELAY_MS = 110
WHEEL_COALESCE_MS = 16
SHARP_SETTLE_MS = 110
MAX_CACHE_EDGE = 3072
MAX_CACHE_PIXELS = 3072 * 2048


def _is_qt_deleted(obj: Optional[QObject]) -> bool:
    if obj is None:
        return True
    if _qt_sip is not None:
        try:
            return bool(_qt_sip.isdeleted(obj))
        except Exception:
            pass
    return False


class InstantHoverTip(QWidget):
    """零延迟切换的高定即时悬浮提示胶囊（严格 2:1 留白，带快捷键微胶囊，不抢焦点，供贴屏与画板共用）。"""

    def __init__(self, *, is_light: bool = False, owner: Optional[QWidget] = None) -> None:
        super().__init__(None)
        self._is_light = bool(is_light)
        self._label = ""
        self._shortcut = ""
        self._anchor_rect = QRect()
        self._owner: Optional[QWidget] = None
        self._owner_window: Optional[QWidget] = None
        self._app_hooked = False

        self._delay_timer = QTimer(self)
        self._delay_timer.setSingleShot(True)
        self._delay_timer.setInterval(TIP_INITIAL_DELAY_MS)
        self._delay_timer.timeout.connect(self._reveal_now)

        self.setWindowFlags(
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._hook_app_lifecycle()
        if owner is not None:
            self.attach_owner(owner)

    def _hook_app_lifecycle(self) -> None:
        app = QApplication.instance()
        if app is None or self._app_hooked:
            return
        self._app_hooked = True
        try:
            app.applicationStateChanged.connect(self._on_app_state_changed)
            app.aboutToQuit.connect(self._on_app_about_to_quit)
        except Exception:
            pass

    def _on_app_state_changed(self, state) -> None:
        if _is_qt_deleted(self):
            return
        if state != Qt.ApplicationState.ApplicationActive:
            self.hide_tip()

    def _on_app_about_to_quit(self) -> None:
        if _is_qt_deleted(self):
            return
        try:
            self.hide_tip()
            self.close()
        except RuntimeError:
            pass

    def _detach_owner(self) -> None:
        for watched in (self._owner, self._owner_window):
            if watched is not None and not _is_qt_deleted(watched):
                try:
                    watched.removeEventFilter(self)
                except RuntimeError:
                    pass
        self._owner = None
        self._owner_window = None

    def attach_owner(self, owner: Optional[QWidget]) -> None:
        """绑定宿主控件：宿主移动、缩放、隐藏、失焦或销毁时自动隐藏/清理提示胶囊。"""
        self._detach_owner()
        if owner is None or _is_qt_deleted(owner):
            return
        self._owner = owner
        owner.installEventFilter(self)
        top_win = owner.window()
        if top_win is not None and top_win is not owner and not _is_qt_deleted(top_win):
            self._owner_window = top_win
            top_win.installEventFilter(self)
        try:
            owner.destroyed.connect(self._on_owner_destroyed)
        except Exception:
            pass

    def _on_owner_destroyed(self, _obj=None) -> None:
        if _is_qt_deleted(self):
            return
        self._owner = None
        self._owner_window = None
        try:
            self.hide_tip()
            self.close()
            self.deleteLater()
        except RuntimeError:
            pass

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if _is_qt_deleted(self):
            return False
        etype = event.type()
        if etype in (
            QEvent.Type.Move,
            QEvent.Type.Resize,
            QEvent.Type.Hide,
            QEvent.Type.Close,
            QEvent.Type.WindowDeactivate,
            QEvent.Type.Leave,
        ):
            self.hide_tip()
        return super().eventFilter(watched, event)

    @property
    def current_text(self) -> str:
        return self._label

    @property
    def current_shortcut(self) -> str:
        return self._shortcut

    def set_theme(self, is_light: bool) -> None:
        if _is_qt_deleted(self):
            return
        self._is_light = bool(is_light)
        if self.isVisible():
            self.update()

    def request_show(self, anchor_global_rect: QRect, label: str, shortcut: str = "", *, instant: bool = False) -> None:
        if _is_qt_deleted(self):
            return
        if not label:
            self.hide_tip()
            return
        if self._owner is not None:
            if _is_qt_deleted(self._owner) or not self._owner.isVisible():
                self.hide_tip()
                return
        self._anchor_rect = QRect(anchor_global_rect)
        self._label = label
        self._shortcut = shortcut
        if instant or self.isVisible():
            self._delay_timer.stop()
            self._reveal_now()
        else:
            self._delay_timer.start()

    def hide_tip(self) -> None:
        if _is_qt_deleted(self):
            return
        try:
            if not _is_qt_deleted(self._delay_timer):
                self._delay_timer.stop()
            if self.isVisible():
                self.hide()
        except RuntimeError:
            pass

    def closeEvent(self, event) -> None:
        self._detach_owner()
        try:
            if not _is_qt_deleted(self._delay_timer):
                self._delay_timer.stop()
        except RuntimeError:
            pass
        super().closeEvent(event)

    def _compute_size(self) -> Tuple[int, int]:
        lf = QFont("Microsoft YaHei UI", 8)
        lf.setWeight(QFont.Weight.Medium)
        fm_l = QFontMetrics(lf)
        text_w = fm_l.horizontalAdvance(self._label)
        text_h = fm_l.height()

        extra_w = 0
        if self._shortcut:
            sf = QFont("Consolas", 8)
            sf.setStyleHint(QFont.StyleHint.Monospace)
            fm_s = QFontMetrics(sf)
            extra_w = 8 + fm_s.horizontalAdvance(self._shortcut) + 10

        pad_x, pad_y = 10, 5
        w = text_w + extra_w + pad_x * 2 + 4
        h = max(text_h, 15) + pad_y * 2 + 4
        return int(w), int(h)

    def _reveal_now(self) -> None:
        if _is_qt_deleted(self) or not self._label:
            return
        if self._owner is not None:
            if _is_qt_deleted(self._owner) or not self._owner.isVisible():
                self.hide_tip()
                return
        w, h = self._compute_size()
        self.resize(w, h)

        anchor = self._anchor_rect
        x = anchor.center().x() - w // 2
        y = anchor.bottom() + 7

        screen = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if y + h > avail.bottom() - 6:
                y = anchor.top() - h - 7
            x = max(avail.left() + 6, min(avail.right() - w - 6, x))
            y = max(avail.top() + 6, min(avail.bottom() - h - 6, y))

        self.move(x, y)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        body = QRectF(2.0, 2.0, self.width() - 4.0, self.height() - 4.0)

        if self._is_light:
            bg = QColor(253, 254, 255, 248)
            bd = QColor(15, 23, 42, 30)
            fg = QColor("#111827")
            key_bg = QColor(15, 23, 42, 13)
            key_fg = QColor("#425066")
            shadow_col = QColor(15, 23, 42, 24)
            top_hi = QColor(255, 255, 255, 210)
        else:
            bg = QColor(18, 21, 28, 246)
            bd = QColor(255, 255, 255, 36)
            fg = QColor("#F1F4F9")
            key_bg = QColor(255, 255, 255, 22)
            key_fg = QColor("#A8B3C7")
            shadow_col = QColor(0, 0, 0, 60)
            top_hi = QColor(255, 255, 255, 28)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shadow_col)
        p.drawRoundedRect(body.adjusted(0.0, 1.0, 0.0, 1.6), 8.5, 8.5)

        p.setBrush(bg)
        p.setPen(QPen(bd, 1.0))
        p.drawRoundedRect(body, 8.0, 8.0)

        p.setPen(QPen(top_hi, 1.0))
        p.drawLine(QPointF(body.left() + 8.0, body.top() + 1.0), QPointF(body.right() - 8.0, body.top() + 1.0))

        lf = QFont("Microsoft YaHei UI", 8)
        lf.setWeight(QFont.Weight.Medium)
        p.setFont(lf)
        fm_l = QFontMetrics(lf)
        lw = fm_l.horizontalAdvance(self._label)
        x = body.left() + 10.0
        p.setPen(fg)
        p.drawText(QRectF(x, body.top(), lw + 2.0, body.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._label)

        if self._shortcut:
            sf = QFont("Consolas", 8)
            sf.setStyleHint(QFont.StyleHint.Monospace)
            p.setFont(sf)
            fm_s = QFontMetrics(sf)
            kw = fm_s.horizontalAdvance(self._shortcut) + 10.0
            kh = min(body.height() - 6.0, float(fm_s.height()) + 3.0)
            kr = QRectF(x + lw + 8.0, body.center().y() - kh * 0.5, kw, kh)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(key_bg)
            p.drawRoundedRect(kr, 4.5, 4.5)
            p.setPen(key_fg)
            p.drawText(kr, Qt.AlignmentFlag.AlignCenter, self._shortcut)


_ACTIVE_TOAST_PILLS: List[InstantHoverTip] = []
_TOAST_QUIT_HOOKED_APP: Optional[QObject] = None


def _dismiss_toast_pill(tip: InstantHoverTip) -> None:
    try:
        _ACTIVE_TOAST_PILLS.remove(tip)
    except ValueError:
        pass
    if _is_qt_deleted(tip):
        return
    try:
        tip.hide_tip()
        tip.close()
        tip.deleteLater()
    except RuntimeError:
        pass


def _cleanup_all_toast_pills() -> None:
    for pill in list(_ACTIVE_TOAST_PILLS):
        _dismiss_toast_pill(pill)
    _ACTIVE_TOAST_PILLS.clear()


def show_floating_toast(text: str, anchor: Optional[QPoint] = None, *, duration_ms: int = 900, is_light: bool = False) -> InstantHoverTip:
    """在光标或指定位置附近弹出极简自动消失轻提示（如截屏复制完成提示），不抢焦点。"""
    global _TOAST_QUIT_HOOKED_APP
    app = QApplication.instance()
    if app is not None and app is not _TOAST_QUIT_HOOKED_APP:
        _TOAST_QUIT_HOOKED_APP = app
        try:
            app.aboutToQuit.connect(_cleanup_all_toast_pills)
        except Exception:
            pass

    # 连续触发时先清理旧提示，杜绝同位堆叠遮挡
    _cleanup_all_toast_pills()

    tip = InstantHoverTip(is_light=is_light)
    pt = anchor if anchor is not None else QCursor.pos()
    tip.request_show(QRect(pt.x() - 2, pt.y() - 28, 4, 4), text, "", instant=True)
    _ACTIVE_TOAST_PILLS.append(tip)

    def _cleanup() -> None:
        _dismiss_toast_pill(tip)

    # 挂在 tip 父对象下，对象提前销毁时定时器自动失效，绝不抛出 RuntimeError
    timer = QTimer(tip)
    timer.setSingleShot(True)
    timer.timeout.connect(_cleanup)
    timer.start(max(300, int(duration_ms)))
    return tip


def clamp_pin_scale(scale: float) -> float:
    return max(MIN_SCALE, min(MAX_SCALE, float(scale)))


def clamp_pin_opacity(opacity: float) -> float:
    return max(MIN_OPACITY, min(MAX_OPACITY, float(opacity)))


def draw_compact_icon(painter: QPainter, kind: str, rect: QRectF, color: QColor) -> None:
    """绘制 13px 统一线性矢量图标（圆角端点、抗锯齿、高 DPI 零发虚）。"""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    s = min(rect.width(), rect.height()) / 13.0

    def p(x: float, y: float) -> QPointF:
        return QPointF(rect.left() + x * s, rect.top() + y * s)

    if kind == "ask":
        path = QPainterPath()
        path.moveTo(p(6.5, 1.2))
        path.quadTo(p(6.5, 6.5), p(11.8, 6.5))
        path.quadTo(p(6.5, 6.5), p(6.5, 11.8))
        path.quadTo(p(6.5, 6.5), p(1.2, 6.5))
        path.quadTo(p(6.5, 6.5), p(6.5, 1.2))
        painter.drawPath(path)
    elif kind == "board":
        painter.drawRoundedRect(QRectF(rect.left() + 1.4 * s, rect.top() + 1.8 * s, 4.3 * s, 5.0 * s), 1.0 * s, 1.0 * s)
        painter.drawRoundedRect(QRectF(rect.left() + 7.3 * s, rect.top() + 1.8 * s, 4.3 * s, 3.3 * s), 1.0 * s, 1.0 * s)
        painter.drawRoundedRect(QRectF(rect.left() + 1.4 * s, rect.top() + 8.4 * s, 4.3 * s, 2.8 * s), 0.9 * s, 0.9 * s)
        painter.drawRoundedRect(QRectF(rect.left() + 7.3 * s, rect.top() + 6.7 * s, 4.3 * s, 4.5 * s), 1.0 * s, 1.0 * s)
    elif kind == "copy":
        painter.drawRoundedRect(QRectF(rect.left() + 4.5 * s, rect.top() + 4.3 * s, 6.8 * s, 7.0 * s), 1.3 * s, 1.3 * s)
        path = QPainterPath()
        path.moveTo(p(4.5, 8.8))
        path.lineTo(p(3.0, 8.8))
        path.quadTo(p(1.8, 8.8), p(1.8, 7.6))
        path.lineTo(p(1.8, 3.0))
        path.quadTo(p(1.8, 1.8), p(3.0, 1.8))
        path.lineTo(p(7.6, 1.8))
        path.quadTo(p(8.8, 1.8), p(8.8, 3.0))
        path.lineTo(p(8.8, 4.3))
        painter.drawPath(path)
    elif kind == "save":
        painter.drawLine(p(6.5, 2.0), p(6.5, 8.3))
        painter.drawLine(p(4.1, 6.1), p(6.5, 8.5))
        painter.drawLine(p(8.9, 6.1), p(6.5, 8.5))
        path = QPainterPath()
        path.moveTo(p(2.2, 8.5))
        path.lineTo(p(2.2, 10.2))
        path.quadTo(p(2.2, 11.2), p(3.2, 11.2))
        path.lineTo(p(9.8, 11.2))
        path.quadTo(p(10.8, 11.2), p(10.8, 10.2))
        path.lineTo(p(10.8, 8.5))
        painter.drawPath(path)
    elif kind == "pin":
        # 1:1 复刻 QuickAsk 主界面同款 Lucide 图钉矢量路径（24×24 坐标归一化）
        u = min(rect.width(), rect.height()) / 24.0
        ox = rect.center().x() - 12.0 * u
        oy = rect.center().y() - 12.0 * u

        def q(x: float, y: float) -> QPointF:
            return QPointF(ox + x * u, oy + y * u)

        painter.drawLine(q(12.0, 16.5), q(12.0, 22.0))
        body = QPainterPath()
        body.moveTo(q(7.5, 4.0))
        body.lineTo(q(16.5, 4.0))
        body.lineTo(q(16.5, 5.2))
        body.lineTo(q(15.2, 5.8))
        body.lineTo(q(15.2, 10.8))
        body.quadTo(q(15.2, 12.0), q(16.3, 12.6))
        body.lineTo(q(18.0, 13.5))
        body.quadTo(q(19.0, 14.0), q(19.0, 15.2))
        body.lineTo(q(19.0, 16.2))
        body.lineTo(q(5.0, 16.2))
        body.lineTo(q(5.0, 15.2))
        body.quadTo(q(5.0, 14.0), q(6.0, 13.5))
        body.lineTo(q(7.7, 12.6))
        body.quadTo(q(8.8, 12.0), q(8.8, 10.8))
        body.lineTo(q(8.8, 5.8))
        body.lineTo(q(7.5, 5.2))
        body.closeSubpath()
        painter.drawPath(body)
    elif kind == "check":
        # 纤细优雅小对勾
        painter.drawLine(p(2.6, 6.9), p(5.3, 9.6))
        painter.drawLine(p(5.3, 9.6), p(10.5, 3.8))
    elif kind == "reset":
        arc_box = QRectF(rect.left() + 2.1 * s, rect.top() + 2.1 * s, 8.8 * s, 8.8 * s)
        painter.drawArc(arc_box, 35 * 16, 285 * 16)
        painter.drawLine(p(9.2, 1.8), p(10.7, 4.1))
        painter.drawLine(p(10.7, 4.1), p(8.1, 4.4))
    elif kind == "opacity":
        painter.drawEllipse(QRectF(rect.left() + 2.0 * s, rect.top() + 2.0 * s, 9.0 * s, 9.0 * s))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        half = QPainterPath()
        half.moveTo(p(6.5, 2.2))
        half.arcTo(QRectF(rect.left() + 2.2 * s, rect.top() + 2.2 * s, 8.6 * s, 8.6 * s), 90, -180)
        half.closeSubpath()
        painter.drawPath(half)
    elif kind == "close":
        painter.drawLine(p(3.1, 3.1), p(9.9, 9.9))
        painter.drawLine(p(9.9, 3.1), p(3.1, 9.9))
    elif kind == "rotate":
        arc_box = QRectF(rect.left() + 2.2 * s, rect.top() + 2.2 * s, 8.6 * s, 8.6 * s)
        painter.drawArc(arc_box, 40 * 16, 270 * 16)
        painter.drawLine(p(8.9, 1.8), p(10.6, 3.9))
        painter.drawLine(p(10.6, 3.9), p(8.0, 4.3))
    elif kind == "flip_h":
        painter.drawLine(p(6.5, 1.8), p(6.5, 11.2))
        painter.drawLine(p(4.6, 4.0), p(2.0, 6.5))
        painter.drawLine(p(2.0, 6.5), p(4.6, 9.0))
        painter.drawLine(p(8.4, 4.0), p(11.0, 6.5))
        painter.drawLine(p(11.0, 6.5), p(8.4, 9.0))
    elif kind == "flip_v":
        painter.drawLine(p(1.8, 6.5), p(11.2, 6.5))
        painter.drawLine(p(4.0, 4.6), p(6.5, 2.0))
        painter.drawLine(p(6.5, 2.0), p(9.0, 4.6))
        painter.drawLine(p(4.0, 8.4), p(6.5, 11.0))
        painter.drawLine(p(6.5, 11.0), p(9.0, 8.4))
    elif kind == "grid":
        for gx in (2.0, 7.2):
            for gy in (2.0, 7.2):
                painter.drawRoundedRect(QRectF(rect.left() + gx * s, rect.top() + gy * s, 3.8 * s, 3.8 * s), 0.9 * s, 0.9 * s)
    elif kind == "layer_up":
        painter.drawLine(p(6.5, 2.2), p(6.5, 10.6))
        painter.drawLine(p(3.6, 5.1), p(6.5, 2.2))
        painter.drawLine(p(9.4, 5.1), p(6.5, 2.2))
    elif kind == "layer_down":
        painter.drawLine(p(6.5, 2.4), p(6.5, 10.8))
        painter.drawLine(p(3.6, 7.9), p(6.5, 10.8))
        painter.drawLine(p(9.4, 7.9), p(6.5, 10.8))
    elif kind == "trash":
        painter.drawLine(p(2.4, 3.4), p(10.6, 3.4))
        painter.drawLine(p(4.8, 2.0), p(8.2, 2.0))
        painter.drawRoundedRect(QRectF(rect.left() + 3.4 * s, rect.top() + 3.4 * s, 6.2 * s, 7.6 * s), 1.1 * s, 1.1 * s)
    elif kind == "open":
        path = QPainterPath()
        path.moveTo(p(1.8, 3.8))
        path.quadTo(p(1.8, 2.6), p(3.0, 2.6))
        path.lineTo(p(5.4, 2.6))
        path.lineTo(p(6.6, 4.0))
        path.lineTo(p(10.2, 4.0))
        path.quadTo(p(11.2, 4.0), p(11.2, 5.0))
        path.lineTo(p(11.2, 9.8))
        path.quadTo(p(11.2, 10.8), p(10.2, 10.8))
        path.lineTo(p(3.0, 10.8))
        path.quadTo(p(1.8, 10.8), p(1.8, 9.8))
        path.closeSubpath()
        painter.drawPath(path)

    painter.restore()


@dataclass
class MenuRowSpec:
    """自绘紧凑悬浮菜单单行配置。"""

    kind: str  # "action" | "toggle" | "segments" | "separator"
    label: str = ""
    icon: str = ""
    shortcut: str = ""
    checked: bool = False
    danger: bool = False
    accent: bool = False
    callback: Optional[Callable[[], None]] = None
    segments: Optional[Sequence[Tuple[str, bool, Callable[[], None]]]] = None


_ACTIVE_CONTEXT_MENU: Optional["CompactContextMenu"] = None


class CompactContextMenu(QWidget):
    """纯 PyQt5 高定自绘紧凑右键悬浮菜单（零空白浪费，支持深浅双色、线性图标、拨片开关与内联分段胶囊）。"""

    def __init__(
        self,
        rows: Sequence[MenuRowSpec],
        *,
        is_light: bool = False,
        width: Optional[int] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._rows: List[MenuRowSpec] = list(rows)
        self._is_light = bool(is_light)
        self._explicit_width = int(width) if width is not None else None
        self._card_w = 180
        self._hover_row = -1
        self._hover_seg = -1
        self._pressed_row = -1
        self._pressed_seg = -1
        self._row_rects: List[QRectF] = []
        self._seg_rects: List[List[QRectF]] = []

        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(110)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._rebuild_geometry()

    def action_labels(self) -> List[str]:
        return [r.label for r in self._rows if r.kind != "separator" and r.label]

    @staticmethod
    def _measure_segment_widths(segments: Sequence[Tuple[str, bool, Callable[[], None]]], fm_mono: QFontMetrics) -> List[float]:
        return [max(24.0, float(fm_mono.horizontalAdvance(str(lbl)) + 10)) for lbl, _act, _cb in segments]

    def _measure_compact_width(self) -> int:
        """按实际内容紧致测算卡片宽度，与 paintEvent 布局严格一致，杜绝截断与快捷键重叠。"""
        if self._explicit_width is not None:
            return max(160, self._explicit_width)

        text_font = QFont("Microsoft YaHei UI", 9)
        accent_font = QFont(text_font)
        accent_font.setWeight(QFont.Weight.DemiBold)
        mono_font = QFont("Consolas", 8)
        mono_font.setStyleHint(QFont.StyleHint.Monospace)

        fm_text = QFontMetrics(text_font)
        fm_accent = QFontMetrics(accent_font)
        fm_mono = QFontMetrics(mono_font)

        # 总水平外边距：左 = MENU_PAD_X + MENU_ROW_PAD_X (14px)，右 = 14px；上下总留白 = 7px (严格 2:1)
        side_total = (MENU_PAD_X + MENU_ROW_PAD_X) * 2
        icon_block = 13 + 8  # 与 paintEvent 中 icon(13px) + 8px 间距严格对齐
        max_w = 168

        for row in self._rows:
            if row.kind == "separator":
                continue
            fm = fm_accent if row.accent else fm_text
            label_w = fm.horizontalAdvance(row.label)
            if row.kind == "segments":
                seg_ws = self._measure_segment_widths(row.segments or (), fm_mono)
                n = len(seg_ws)
                pills_w = sum(seg_ws) + max(0, n - 1) * 3.0
                need = side_total + icon_block + label_w + 12 + pills_w + 2
            elif row.kind == "toggle":
                if row.shortcut:
                    sc_w = fm_mono.horizontalAdvance(row.shortcut) + 2
                    # 标签 + 12px 间距 + 快捷键 + 6px 间距 + 11px 对勾槽位 + 2px 余量
                    need = side_total + icon_block + label_w + 12 + sc_w + 6 + 11 + 2
                else:
                    # 标签 + 12px 间距 + 11px 对勾槽位 + 2px 余量
                    need = side_total + icon_block + label_w + 12 + 11 + 2
            elif row.shortcut:
                sc_w = fm_mono.horizontalAdvance(row.shortcut) + 2
                # 标签 + 14px 间距 + 快捷键 + 2px 余量
                need = side_total + icon_block + label_w + 14 + sc_w + 2
            else:
                need = side_total + icon_block + label_w + 6
            if need > max_w:
                max_w = need
        return int(round(max_w))

    def _rebuild_geometry(self) -> None:
        self._card_w = self._measure_compact_width()
        self._row_rects = []
        self._seg_rects = []
        y = float(MENU_SHADOW_PAD + MENU_PAD_Y)
        left = float(MENU_SHADOW_PAD + MENU_PAD_X)
        inner_w = float(self._card_w - MENU_PAD_X * 2)
        mono_font = QFont("Consolas", 8)
        mono_font.setStyleHint(QFont.StyleHint.Monospace)
        fm_mono = QFontMetrics(mono_font)

        for row in self._rows:
            if row.kind == "separator":
                h = float(MENU_SEP_H)
            elif row.kind == "segments":
                h = float(MENU_SEG_ROW_H)
            else:
                h = float(MENU_ROW_H)
            rect = QRectF(left, y, inner_w, h)
            self._row_rects.append(rect)

            segs: List[QRectF] = []
            if row.kind == "segments" and row.segments:
                seg_ws = self._measure_segment_widths(row.segments, fm_mono)
                pill_gap = 3.0
                pills_w = sum(seg_ws) + max(0, len(seg_ws) - 1) * pill_gap
                px = rect.right() - MENU_ROW_PAD_X - pills_w
                py = rect.top() + 3.0
                ph = rect.height() - 6.0
                for pw in seg_ws:
                    segs.append(QRectF(px, py, pw, ph))
                    px += pw + pill_gap
            self._seg_rects.append(segs)
            y += h

        card_h = int(round(y - MENU_SHADOW_PAD + MENU_PAD_Y))
        self.setFixedSize(self._card_w + MENU_SHADOW_PAD * 2, card_h + MENU_SHADOW_PAD * 2)

    def popup_at(self, global_pos: QPoint) -> None:
        global _ACTIVE_CONTEXT_MENU
        prev = _ACTIVE_CONTEXT_MENU
        if prev is not None and prev is not self and not _is_qt_deleted(prev):
            try:
                prev.close()
                QApplication.sendPostedEvents(prev, QEvent.Type.DeferredDelete)
            except RuntimeError:
                pass
        _ACTIVE_CONTEXT_MENU = self

        screen = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
        x = global_pos.x() - MENU_SHADOW_PAD + 2
        y = global_pos.y() - MENU_SHADOW_PAD + 2
        if screen is not None:
            avail = screen.availableGeometry()
            card_w = self.width() - MENU_SHADOW_PAD * 2
            card_h = self.height() - MENU_SHADOW_PAD * 2
            if x + MENU_SHADOW_PAD + card_w > avail.right() - 6:
                x = global_pos.x() - card_w - MENU_SHADOW_PAD - 2
            if y + MENU_SHADOW_PAD + card_h > avail.bottom() - 6:
                y = global_pos.y() - card_h - MENU_SHADOW_PAD - 2
            x = max(avail.left() + 6 - MENU_SHADOW_PAD, min(x, avail.right() - card_w - 6 - MENU_SHADOW_PAD))
            y = max(avail.top() + 6 - MENU_SHADOW_PAD, min(y, avail.bottom() - card_h - 6 - MENU_SHADOW_PAD))

        self._hover_row = -1
        self._hover_seg = -1
        self._pressed_row = -1
        self._pressed_seg = -1
        self.move(int(x), int(y))
        self._fade_anim.stop()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self._fade_anim.setStartValue(0.0)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def closeEvent(self, event) -> None:
        global _ACTIVE_CONTEXT_MENU
        try:
            if not _is_qt_deleted(self._fade_anim):
                self._fade_anim.stop()
        except RuntimeError:
            pass
        if _ACTIVE_CONTEXT_MENU is self:
            _ACTIVE_CONTEXT_MENU = None
        super().closeEvent(event)

    def _hit_test(self, pos: QPoint) -> Tuple[int, int]:
        pt = QPointF(pos)
        for idx, rect in enumerate(self._row_rects):
            row = self._rows[idx]
            if row.kind == "separator":
                continue
            if rect.contains(pt):
                if row.kind == "segments":
                    for sidx, srect in enumerate(self._seg_rects[idx]):
                        if srect.contains(pt):
                            return idx, sidx
                    return idx, -1
                return idx, -1
        return -1, -1

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        r_idx, s_idx = self._hit_test(event.position().toPoint())
        if r_idx != self._hover_row or s_idx != self._hover_seg:
            self._hover_row = r_idx
            self._hover_seg = s_idx
            self.update()
        if r_idx >= 0 and (self._rows[r_idx].kind != "segments" or s_idx >= 0):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def leaveEvent(self, event) -> None:
        self._hover_row = -1
        self._hover_seg = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed_row, self._pressed_seg = self._hit_test(event.position().toPoint())
            self.update()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        r_idx, s_idx = self._hit_test(event.position().toPoint())
        pressed_row, pressed_seg = self._pressed_row, self._pressed_seg
        self._pressed_row = -1
        self._pressed_seg = -1
        if r_idx < 0:
            self._fade_anim.stop()
            self.close()
            return
        # 若经历过按下且拖离到了其他行/段位，不误触发目标行
        if pressed_row >= 0 and (r_idx != pressed_row or s_idx != pressed_seg):
            return
        row = self._rows[r_idx]
        if row.kind == "segments":
            if row.segments and 0 <= s_idx < len(row.segments):
                _, _, cb = row.segments[s_idx]
                self._fade_anim.stop()
                self.close()
                cb()
            return
        cb = row.callback
        self._fade_anim.stop()
        self.close()
        if cb is not None:
            cb()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self._fade_anim.stop()
            self.close()
            event.accept()
            return
        navigable = [i for i, r in enumerate(self._rows) if r.kind in ("action", "toggle")]
        if not navigable:
            return
        if key == Qt.Key.Key_Down:
            if self._hover_row not in navigable:
                self._hover_row = navigable[0]
            else:
                self._hover_row = navigable[(navigable.index(self._hover_row) + 1) % len(navigable)]
            self.update()
            return
        if key == Qt.Key.Key_Up:
            if self._hover_row not in navigable:
                self._hover_row = navigable[-1]
            else:
                self._hover_row = navigable[(navigable.index(self._hover_row) - 1) % len(navigable)]
            self.update()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._hover_row in navigable:
                cb = self._rows[self._hover_row].callback
                self._fade_anim.stop()
                self.close()
                if cb is not None:
                    cb()
                return
        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        card = QRectF(
            MENU_SHADOW_PAD,
            MENU_SHADOW_PAD,
            self.width() - MENU_SHADOW_PAD * 2,
            self.height() - MENU_SHADOW_PAD * 2,
        )
        radius = 11.0

        # 偏移多层柔影
        p.setPen(Qt.PenStyle.NoPen)
        for spread, y_off, alpha in ((8.0, 4.0, 12), (5.0, 2.5, 20), (2.0, 1.0, 32)):
            p.setBrush(QColor(4, 6, 12, alpha))
            p.drawRoundedRect(
                card.adjusted(-spread, -spread + y_off, spread, spread + y_off),
                radius + spread * 0.35,
                radius + spread * 0.35,
            )

        if self._is_light:
            bg_col = QColor(255, 255, 255, 250)
            border_col = QColor(15, 23, 42, 30)
            sep_col = QColor(15, 23, 42, 20)
            fg_main = QColor("#111827")
            fg_muted = QColor("#526075")
            hover_bg = QColor(15, 23, 42, 16)
            press_bg = QColor(15, 23, 42, 26)
            danger_bg = QColor(220, 38, 38, 22)
            danger_fg = QColor("#B91C1C")
            seg_bg = QColor(15, 23, 42, 12)
            seg_active_bg = QColor("#14171F")
            seg_active_fg = QColor("#FFFFFF")
            accent_bg = QColor(2, 132, 199, 28)
            accent_bd = QColor(2, 132, 199, 76)
            accent_fg = QColor("#0369A1")
            top_hi = QColor(255, 255, 255, 220)
        else:
            bg_col = QColor(21, 23, 29, 248)
            border_col = QColor(255, 255, 255, 30)
            sep_col = QColor(255, 255, 255, 20)
            fg_main = QColor("#F1F4F9")
            fg_muted = QColor("#9AA4B8")
            hover_bg = QColor(255, 255, 255, 20)
            press_bg = QColor(255, 255, 255, 32)
            danger_bg = QColor(239, 68, 68, 36)
            danger_fg = QColor("#FCA5A5")
            seg_bg = QColor(255, 255, 255, 14)
            seg_active_bg = QColor("#F2F4F8")
            seg_active_fg = QColor("#0D0E12")
            accent_bg = QColor(56, 189, 248, 36)
            accent_bd = QColor(125, 211, 252, 84)
            accent_fg = QColor("#7DD3FC")
            top_hi = QColor(255, 255, 255, 26)

        p.setBrush(bg_col)
        p.drawRoundedRect(card, radius, radius)
        if not self._is_light:
            sheen = QLinearGradient(card.topLeft(), card.bottomLeft())
            sheen.setColorAt(0.0, QColor(255, 255, 255, 10))
            sheen.setColorAt(0.3, QColor(255, 255, 255, 2))
            sheen.setColorAt(1.0, QColor(0, 0, 0, 12))
            p.setBrush(QBrush(sheen))
            p.drawRoundedRect(card, radius, radius)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(border_col, 1.0))
        p.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)
        p.setPen(QPen(top_hi, 1.0))
        p.drawLine(QPointF(card.left() + 10.0, card.top() + 1.2), QPointF(card.right() - 10.0, card.top() + 1.2))

        text_font = QFont("Microsoft YaHei UI", 9)
        text_font.setWeight(QFont.Weight.Normal)
        accent_font = QFont(text_font)
        accent_font.setWeight(QFont.Weight.DemiBold)
        mono_font = QFont("Consolas", 8)
        mono_font.setStyleHint(QFont.StyleHint.Monospace)
        fm_text = QFontMetrics(text_font)
        fm_accent = QFontMetrics(accent_font)
        fm_mono = QFontMetrics(mono_font)

        for idx, (row, rect) in enumerate(zip(self._rows, self._row_rects)):
            if row.kind == "separator":
                sy = rect.center().y()
                p.setPen(QPen(sep_col, 1.0))
                p.drawLine(QPointF(rect.left() + MENU_ROW_PAD_X, sy), QPointF(rect.right() - MENU_ROW_PAD_X, sy))
                continue

            is_hover = idx == self._hover_row
            is_pressed = idx == self._pressed_row

            if row.kind == "segments":
                icon_r = QRectF(rect.left() + MENU_ROW_PAD_X, rect.center().y() - 6.5, 13.0, 13.0)
                draw_compact_icon(p, row.icon or "opacity", icon_r, fg_muted)
                p.setFont(text_font)
                p.setPen(fg_muted)
                lbl_left = icon_r.right() + 8.0
                if self._seg_rects[idx]:
                    lbl_right = self._seg_rects[idx][0].left() - 8.0
                else:
                    lbl_right = rect.right() - MENU_ROW_PAD_X
                lbl_w = max(0.0, lbl_right - lbl_left)
                lbl_text = fm_text.elidedText(row.label, Qt.TextElideMode.ElideRight, int(lbl_w + 1))
                p.drawText(QRectF(lbl_left, rect.top(), lbl_w, rect.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, lbl_text)

                if row.segments:
                    p.setFont(mono_font)
                    for sidx, ((seg_lbl, active, _cb), srect) in enumerate(zip(row.segments, self._seg_rects[idx])):
                        seg_hover = is_hover and sidx == self._hover_seg
                        seg_press = is_pressed and sidx == self._pressed_seg
                        p.setPen(Qt.PenStyle.NoPen)
                        if active:
                            p.setBrush(seg_active_bg)
                            p.drawRoundedRect(srect, 6.0, 6.0)
                            p.setPen(seg_active_fg)
                        else:
                            p.setBrush(press_bg if seg_press else (hover_bg if seg_hover else seg_bg))
                            p.drawRoundedRect(srect, 6.0, 6.0)
                            p.setPen(fg_main if (seg_hover or seg_press) else fg_muted)
                        p.drawText(srect, Qt.AlignmentFlag.AlignCenter, seg_lbl)
                continue

            if is_hover or is_pressed:
                p.setPen(Qt.PenStyle.NoPen)
                if row.danger:
                    p.setBrush(danger_bg)
                else:
                    p.setBrush(press_bg if is_pressed else hover_bg)
                p.drawRoundedRect(rect, 7.0, 7.0)

            if row.danger:
                fg = danger_fg if is_hover else (QColor("#B91C1C") if self._is_light else QColor("#FCA5A5"))
                icon_col = fg
            elif row.accent:
                fg = QColor("#0B1120") if self._is_light else QColor("#FFFFFF")
                icon_col = accent_fg
            else:
                fg = fg_main
                icon_col = fg_main if is_hover else fg_muted

            icon_r = QRectF(rect.left() + MENU_ROW_PAD_X, rect.center().y() - 6.5, 13.0, 13.0)
            if row.kind == "toggle":
                if row.checked:
                    # 主界面同款强调色激活小底框，语义 100% 统一
                    badge = QRectF(icon_r.center().x() - 9.5, icon_r.center().y() - 9.5, 19.0, 19.0)
                    p.setBrush(accent_bg)
                    p.setPen(QPen(accent_bd, 0.9))
                    p.drawRoundedRect(badge, 5.5, 5.5)
                    toggle_icon_col = accent_fg
                else:
                    toggle_icon_col = fg_main if is_hover else fg_muted
                if row.icon:
                    draw_compact_icon(p, row.icon, icon_r, toggle_icon_col)
            elif row.icon:
                draw_compact_icon(p, row.icon, icon_r, icon_col)

            lbl_left = icon_r.right() + 8.0
            sc_r: Optional[QRectF] = None
            if row.kind == "toggle":
                chk_left = rect.right() - MENU_ROW_PAD_X - 11.0
                if row.shortcut:
                    sc_w = float(fm_mono.horizontalAdvance(row.shortcut)) + 2.0
                    sc_right = (chk_left - 6.0) if row.checked else (rect.right() - MENU_ROW_PAD_X)
                    sc_r = QRectF(sc_right - sc_w, rect.top(), sc_w, rect.height())
                    lbl_right = sc_r.left() - 10.0
                else:
                    lbl_right = chk_left - 10.0
            elif row.shortcut:
                sc_w = float(fm_mono.horizontalAdvance(row.shortcut)) + 2.0
                sc_right = rect.right() - MENU_ROW_PAD_X
                sc_r = QRectF(sc_right - sc_w, rect.top(), sc_w, rect.height())
                lbl_right = sc_r.left() - 12.0
            else:
                lbl_right = rect.right() - MENU_ROW_PAD_X

            lbl_w = max(0.0, lbl_right - lbl_left)
            label_r = QRectF(lbl_left, rect.top(), lbl_w, rect.height())
            row_font = accent_font if row.accent else text_font
            row_fm = fm_accent if row.accent else fm_text
            p.setFont(row_font)
            p.setPen(fg)
            p.drawText(label_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, row_fm.elidedText(row.label, Qt.TextElideMode.ElideRight, int(lbl_w + 1)))

            if row.kind == "toggle":
                # 开启时右侧展示 11px 极细抗锯齿强调色对勾；若配有快捷键，在其左侧轻量标注
                if row.checked:
                    chk_r = QRectF(rect.right() - MENU_ROW_PAD_X - 11.0, rect.center().y() - 5.5, 11.0, 11.0)
                    draw_compact_icon(p, "check", chk_r, accent_fg)
                if sc_r is not None:
                    p.setFont(mono_font)
                    p.setPen(fg_muted)
                    p.drawText(sc_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, row.shortcut)
            elif sc_r is not None:
                p.setFont(mono_font)
                p.setPen(fg_muted)
                p.drawText(sc_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, row.shortcut)


class PinnedImageWindow(QWidget):
    """单张图片悬浮贴屏窗口（60fps 帧合并 + 双阶段缓存缩放 + 原子光标锚点 + 无损旋转镜像 + 即时提示）。"""

    ask_ai_requested = pyqtSignal(str)
    send_to_board_requested = pyqtSignal(str)
    closed = pyqtSignal(object)

    _BTN_SHORTCUTS = {
        "ask": "Enter",
        "board": "",
        "pin": "P",
        "close": "Esc",
    }

    def __init__(
        self,
        pixmap: QPixmap,
        *,
        image_path: Optional[Path] = None,
        anchor: Optional[QPoint] = None,
        source_dpr: Optional[float] = None,
        lang: str = "zh",
        is_light: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        if pixmap.isNull():
            raise ValueError("无法创建空图片的贴屏窗口")

        self._source_pixmap = QPixmap(pixmap)
        self._image_path: Optional[Path] = Path(image_path) if image_path is not None else None
        self._lang = "en" if lang == "en" else "zh"
        self._is_light = bool(is_light)
        self._always_on_top = True
        self._scale = 1.0
        self._last_non_one_scale = 1.0
        self._opacity = 1.0
        self._rotation_deg = 0
        self._transform_ver = 1

        # 双阶段缩放缓存与 60fps 帧合并状态（彻底消除 Windows 透明窗口滚轮缩放卡顿）
        self._cached_pix: Optional[QPixmap] = None
        self._cached_key: Tuple[int, int, int] = (0, 0, 0)
        self._fast_scaling = False
        self._pending_scale: Optional[float] = None
        self._pending_anchor_global: Optional[QPoint] = None
        self._wheel_timer = QTimer(self)
        self._wheel_timer.setSingleShot(True)
        self._wheel_timer.setInterval(WHEEL_COALESCE_MS)
        self._wheel_timer.timeout.connect(self._flush_pending_scale)

        self._sharp_timer = QTimer(self)
        self._sharp_timer.setSingleShot(True)
        self._sharp_timer.setInterval(SHARP_SETTLE_MS)
        self._sharp_timer.timeout.connect(self._settle_sharp_render)

        self._hovered = False
        self._hover_btn = ""
        self._pressed_btn = ""
        self._capsule_alpha = 0.0
        self._pill_rect = QRectF()
        self._pill_opacity = 0.0
        self._pill_danger = 0.0
        self._btn_scales: Dict[str, float] = {"ask": 1.0, "board": 1.0, "pin": 1.0, "close": 1.0}
        self._ui_anim_timer = QTimer(self)
        self._ui_anim_timer.setInterval(16)
        self._ui_anim_timer.timeout.connect(self._step_ui_anim)
        self._dragging = False
        self._drag_start_global = QPoint()
        self._drag_start_win = QPoint()
        self._drag_out_pending = False
        self._drag_out_start_pos = QPoint()
        self._drag_out_active = False
        self._hud_text = ""
        self._hud_timer = QTimer(self)
        self._hud_timer.setSingleShot(True)
        self._hud_timer.timeout.connect(self._clear_hud)
        self._active_menu: Optional[CompactContextMenu] = None
        self._tip = InstantHoverTip(is_light=self._is_light, owner=self)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        screen = QGuiApplication.screenAt(anchor) if anchor is not None else None
        screen = screen or QGuiApplication.primaryScreen()
        pix_dpr = float(self._source_pixmap.devicePixelRatio() or 1.0)
        eff_dpr = float(source_dpr) if (source_dpr is not None and source_dpr > 0.5) else pix_dpr
        self._source_dpr = max(1.0, eff_dpr)
        # 严格保持原始逻辑宽高比，避免细长图/小图初始化即被拉变形
        self._base_w = max(1.0, self._source_pixmap.width() / self._source_dpr)
        self._base_h = max(1.0, self._source_pixmap.height() / self._source_dpr)
        self._img_w = max(1, int(round(self._base_w)))
        self._img_h = max(1, int(round(self._base_h)))

        if screen is not None:
            avail = screen.availableGeometry()
            max_w = max(240.0, avail.width() * 0.65)
            max_h = max(180.0, avail.height() * 0.65)
            fit = min(1.0, max_w / self._base_w, max_h / self._base_h)
            self._scale = clamp_pin_scale(fit)
        else:
            self._scale = 1.0

        self._apply_window_geometry(anchor_global=None, keep_center=False)
        self._place_initial(anchor)

    @property
    def scale_factor(self) -> float:
        return self._scale

    @property
    def pin_opacity(self) -> float:
        return self._opacity

    @property
    def always_on_top(self) -> bool:
        return self._always_on_top

    @property
    def rotation_deg(self) -> int:
        return self._rotation_deg

    @property
    def tip_widget(self) -> InstantHoverTip:
        return self._tip

    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "zh"

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self._tip.set_theme(self._is_light)
        self.update()

    def _compute_target_image_size(self, scale: float) -> Tuple[int, int]:
        """按等比规则计算显示图像尺寸：永不破坏原图宽高比，同时防止缩到看不见。"""
        raw_w = self._base_w * scale
        raw_h = self._base_h * scale
        longest = max(raw_w, raw_h, 1e-6)
        min_longest = min(48.0, max(16.0, max(self._base_w, self._base_h)))
        if longest < min_longest:
            k = min_longest / longest
            raw_w *= k
            raw_h *= k
        return max(1, int(round(raw_w))), max(1, int(round(raw_h)))

    def _image_rect(self) -> QRectF:
        avail_w = max(1.0, float(self.width() - SHADOW_PAD * 2))
        avail_h = max(1.0, float(self.height() - SHADOW_PAD * 2))
        w = min(float(self._img_w), avail_w)
        h = min(float(self._img_h), avail_h)
        ox = (self.width() - w) * 0.5
        oy = (self.height() - h) * 0.5
        return QRectF(ox, oy, w, h)

    def _overlay_capsule_and_buttons(self) -> Tuple[QRectF, List[Tuple[str, QRectF]]]:
        """右上角单一整合式悬浮微胶囊浮岛（Apple 同心圆角 r=9/6，常规 4 键含关闭分隔隔离，窄图平滑降级 2 键）。"""
        img = self._image_rect()
        if img.width() < 66 or img.height() < 40:
            return QRectF(), []
        if img.width() >= 152:
            btn_w, btn_h = 28.0, 24.0
            pad_x, pad_y = 4.0, 3.0
            gap = 3.0
            close_sep = 8.0
            kinds: Tuple[str, ...] = ("ask", "board", "pin", "close")
            total_w = pad_x * 2 + btn_w * len(kinds) + gap * (len(kinds) - 2) + close_sep
        else:
            btn_w, btn_h = 24.0, 22.0
            pad_x, pad_y = 3.0, 3.0
            gap = 5.0
            close_sep = 0.0
            kinds = ("ask", "close")
            total_w = pad_x * 2 + btn_w * len(kinds) + gap * (len(kinds) - 1)
        total_h = pad_y * 2 + btn_h
        capsule = QRectF(img.right() - total_w - 7.0, img.top() + 7.0, total_w, total_h)
        bx = capsule.left() + pad_x
        by = capsule.top() + pad_y
        btns: List[Tuple[str, QRectF]] = []
        cur_x = bx
        for idx, k in enumerate(kinds):
            if close_sep > 0.0 and k == "close":
                cur_x += close_sep - gap
            btns.append((k, QRectF(cur_x, by, btn_w, btn_h)))
            cur_x += btn_w + (gap if idx < len(kinds) - 1 else 0.0)
        return capsule, btns

    def _hit_overlay_button(self, pos: QPoint) -> Tuple[str, Optional[QRectF]]:
        if not self._hovered:
            return "", None
        pt = QPointF(pos)
        _, btns = self._overlay_capsule_and_buttons()
        for kind, rect in btns:
            if rect.contains(pt):
                return kind, rect
        return "", None

    def _place_initial(self, anchor: Optional[QPoint]) -> None:
        pt = anchor if anchor is not None else QCursor.pos()
        screen = QGuiApplication.screenAt(pt) or QGuiApplication.primaryScreen()
        if screen is None:
            self.move(max(0, pt.x() - self.width() // 2), max(0, pt.y() - self.height() // 2))
            return
        avail = screen.availableGeometry()
        x = pt.x() - self.width() + SHADOW_PAD
        y = pt.y() - self.height() + SHADOW_PAD
        min_x = avail.left() + 8 - SHADOW_PAD
        max_x = max(min_x, avail.right() - self.width() - 8 + SHADOW_PAD)
        min_y = avail.top() + 8 - SHADOW_PAD
        max_y = max(min_y, avail.bottom() - self.height() - 8 + SHADOW_PAD)
        self.move(max(min_x, min(x, max_x)), max(min_y, min(y, max_y)))

    def _apply_window_geometry(
        self,
        *,
        anchor_global: Optional[QPoint] = None,
        keep_center: bool = True,
        clamp_to_screen: bool = False,
    ) -> None:
        """单次原子 setGeometry 更新宽高与位置，保持原图宽高比、支持屏幕回拉并同步拖拽锚点。"""
        old_geo = self.geometry()
        old_img_w = max(1.0, float(self._img_w))
        old_img_h = max(1.0, float(self._img_h))
        old_off_x = (old_geo.width() - old_img_w) * 0.5
        old_off_y = (old_geo.height() - old_img_h) * 0.5

        img_w, img_h = self._compute_target_image_size(self._scale)
        self._img_w = img_w
        self._img_h = img_h
        # 窗口主体保底 48x48 可点可拖，细长图在窗口内等比居中绘制绝不拉伸
        new_w = max(48, img_w) + SHADOW_PAD * 2
        new_h = max(48, img_h) + SHADOW_PAD * 2
        new_off_x = (new_w - img_w) * 0.5
        new_off_y = (new_h - img_h) * 0.5

        if anchor_global is not None and keep_center:
            rx = (anchor_global.x() - (old_geo.x() + old_off_x)) / old_img_w
            ry = (anchor_global.y() - (old_geo.y() + old_off_y)) / old_img_h
            rx = max(0.0, min(1.0, rx))
            ry = max(0.0, min(1.0, ry))
            new_x = int(round(anchor_global.x() - new_off_x - rx * img_w))
            new_y = int(round(anchor_global.y() - new_off_y - ry * img_h))
        elif keep_center:
            cx = old_geo.x() + old_geo.width() * 0.5
            cy = old_geo.y() + old_geo.height() * 0.5
            new_x = int(round(cx - new_w * 0.5))
            new_y = int(round(cy - new_h * 0.5))
        else:
            self.resize(new_w, new_h)
            return

        if clamp_to_screen:
            screen = QGuiApplication.screenAt(old_geo.center()) or QGuiApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                min_x = int(round(avail.left() - new_off_x))
                max_x = int(round(avail.right() + 1 - img_w - new_off_x))
                min_y = int(round(avail.top() - new_off_y))
                max_y = int(round(avail.bottom() + 1 - img_h - new_off_y))
                if max_x >= min_x:
                    new_x = max(min_x, min(new_x, max_x))
                else:
                    new_x = max(avail.left() + 80 - new_w, min(new_x, avail.right() - 80))
                if max_y >= min_y:
                    new_y = max(min_y, min(new_y, max_y))
                else:
                    # 高于可用屏高时优先保证顶部及右上角浮岛留在屏内
                    new_y = min_y

        self.setGeometry(new_x, new_y, new_w, new_h)
        if self._dragging:
            # 拖动中发生滚轮缩放/几何变换后立即重锚拖拽基准，防止下一次移动回跳旧位
            self._drag_start_win = self.pos()
            self._drag_start_global = QPoint(anchor_global) if anchor_global is not None else QCursor.pos()

    def _settle_sharp_render(self) -> None:
        if self._fast_scaling:
            self._fast_scaling = False
            self.update()

    def _flush_pending_scale(self) -> None:
        if self._pending_scale is None:
            return
        target = self._pending_scale
        anchor = self._pending_anchor_global
        self._pending_scale = None
        self._pending_anchor_global = None
        self.set_scale(target, show_hud=True, anchor_global=anchor, fast_preview=True)

    def set_scale(
        self,
        scale: float,
        *,
        show_hud: bool = True,
        anchor_global: Optional[QPoint] = None,
        fast_preview: bool = False,
    ) -> None:
        self._tip.hide_tip()
        if not fast_preview:
            # 显式设定缩放（如按 1 或双击复位）时清除滚轮节流队列，防止 16ms 后被旧值弹回
            self._wheel_timer.stop()
            self._pending_scale = None
            self._pending_anchor_global = None
        new_scale = clamp_pin_scale(scale)
        if abs(new_scale - self._scale) < 1e-4:
            if not fast_preview and self._fast_scaling:
                self._sharp_timer.stop()
                self._fast_scaling = False
                self.update()
            return
        if abs(self._scale - 1.0) > 0.02 and abs(new_scale - 1.0) <= 0.02:
            self._last_non_one_scale = self._scale
        self._scale = new_scale
        self._fast_scaling = bool(fast_preview)
        if self._fast_scaling:
            self._sharp_timer.start()
        else:
            self._sharp_timer.stop()
        self._apply_window_geometry(anchor_global=anchor_global, keep_center=True)
        if show_hud:
            self._show_hud(f"{int(round(self._scale * 100))}%")
        else:
            self.update()

    def _apply_source_transform(self, tr: QTransform) -> None:
        self._tip.hide_tip()
        self._wheel_timer.stop()
        self._pending_scale = None
        self._pending_anchor_global = None
        self._source_pixmap = self._source_pixmap.transformed(tr, Qt.TransformationMode.SmoothTransformation)
        self._image_path = None  # 变换后需导出新图像文件
        self._transform_ver += 1
        self._cached_pix = None
        self._base_w = max(1.0, self._source_pixmap.width() / self._source_dpr)
        self._base_h = max(1.0, self._source_pixmap.height() / self._source_dpr)
        self._fast_scaling = False
        self._apply_window_geometry(anchor_global=None, keep_center=True, clamp_to_screen=True)
        self.update()

    def rotate_cw(self, degrees: int = 90, *, show_hud: bool = True) -> None:
        self._tip.hide_tip()
        deg = int(degrees) % 360
        if deg == 0:
            return
        self._rotation_deg = (self._rotation_deg + deg) % 360
        tr = QTransform()
        tr.rotate(deg)
        self._apply_source_transform(tr)
        if show_hud:
            from i18n import t

            self._show_hud(t("pin_rotated_hud", self._lang, deg=self._rotation_deg))

    def toggle_flip_h(self, *, show_hud: bool = True) -> None:
        self._tip.hide_tip()
        tr = QTransform()
        tr.scale(-1.0, 1.0)
        self._apply_source_transform(tr)
        if show_hud:
            from i18n import t

            self._show_hud(t("pin_flipped_h_hud", self._lang))

    def toggle_flip_v(self, *, show_hud: bool = True) -> None:
        self._tip.hide_tip()
        tr = QTransform()
        tr.scale(1.0, -1.0)
        self._apply_source_transform(tr)
        if show_hud:
            from i18n import t

            self._show_hud(t("pin_flipped_v_hud", self._lang))

    def set_pin_opacity(self, opacity: float, *, show_hud: bool = True) -> None:
        self._tip.hide_tip()
        new_opacity = clamp_pin_opacity(opacity)
        self._opacity = new_opacity
        self.setWindowOpacity(new_opacity)
        if show_hud:
            from i18n import t

            self._show_hud(f"{t('pin_opacity', self._lang)} {int(round(new_opacity * 100))}%")

    def set_always_on_top(self, enabled: bool, *, show_hud: bool = False) -> None:
        self._tip.hide_tip()
        self._always_on_top = bool(enabled)
        was_visible = self.isVisible()
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if was_visible:
            self.show()
            self.raise_()
        if show_hud:
            from i18n import t

            self._show_hud(t("pin_on_hud" if self._always_on_top else "pin_off_hud", self._lang))
        self.update()

    def _show_hud(self, text: str, duration_ms: int = 1050) -> None:
        self._hud_text = text
        self._hud_timer.start(duration_ms)
        self.update()

    def _clear_hud(self) -> None:
        self._hud_text = ""
        self.update()

    def ensure_saved_path(self) -> Optional[Path]:
        """确保贴屏图片有可读磁盘路径，供发给 AI 提问或收入画板使用。"""
        if self._image_path is not None and self._image_path.is_file():
            return self._image_path
        tmp_dir = Path(tempfile.gettempdir()) / "QuickAsk" / "pins"
        try:
            tmp_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            out = tmp_dir / f"pin_{ts}.png"
            if self._source_pixmap.save(str(out), "PNG"):
                self._image_path = out
                return out
        except OSError:
            return None
        return None

    def build_drag_mime_data(self) -> Optional[QMimeData]:
        """构建系统级拖放载荷：同时提供本地 PNG 文件路径与位图，最大化兼容聊天软件与编辑器。"""
        path = self.ensure_saved_path()
        if path is None or not path.is_file():
            return None
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        if not self._source_pixmap.isNull():
            mime.setImageData(self._source_pixmap.toImage())
        return mime

    def _build_drag_preview_pixmap(self, max_edge: int = 128) -> QPixmap:
        """生成拖拽时跟随光标的轻盈圆角缩略图，兼顾辨识度且不遮挡目标聊天框。"""
        edge = max(32, int(max_edge))
        thumb = self._source_pixmap.scaled(edge, edge, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        if thumb.isNull():
            return QPixmap()
        pad = 6
        radius = 8.0
        canvas = QPixmap(thumb.width() + pad * 2, thumb.height() + pad * 2)
        canvas.fill(Qt.GlobalColor.transparent)
        p = QPainter(canvas)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        body = QRectF(pad, pad, thumb.width(), thumb.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 46))
        p.drawRoundedRect(body.adjusted(-1.0, 1.0, 1.0, 2.5), radius + 1.0, radius + 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(body, radius, radius)
        p.save()
        p.setClipPath(clip)
        p.setOpacity(0.92)
        p.drawPixmap(body.topLeft(), thumb)
        p.restore()
        border_col = QColor(15, 23, 42, 64) if self._is_light else QColor(255, 255, 255, 110)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(border_col, 1.2))
        p.drawRoundedRect(body.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
        p.end()
        return canvas

    def start_external_drag(self, *, drag_factory: Optional[Callable[[QWidget], QDrag]] = None) -> Qt.DropAction:
        """执行系统 OLE 拖出：投放成功后自动关闭本贴屏，取消或无效区松手则恢复原样。"""
        if self._drag_out_active or _is_qt_deleted(self):
            return Qt.DropAction.IgnoreAction
        mime = self.build_drag_mime_data()
        if mime is None:
            return Qt.DropAction.IgnoreAction
        self._tip.hide_tip()
        self._dragging = False
        self._drag_out_pending = False
        self._drag_out_active = True
        prev_opacity = self._opacity
        result = Qt.DropAction.IgnoreAction
        try:
            self.setWindowOpacity(min(prev_opacity, 0.45))
            drag = drag_factory(self) if drag_factory is not None else QDrag(self)
            drag.setMimeData(mime)
            preview = self._build_drag_preview_pixmap(128)
            if not preview.isNull():
                drag.setPixmap(preview)
                drag.setHotSpot(QPoint(preview.width() // 2, preview.height() // 2))
            result = drag.exec(Qt.DropAction.CopyAction)
        finally:
            if not _is_qt_deleted(self):
                self._drag_out_active = False
                if result != Qt.DropAction.IgnoreAction:
                    self.close()
                else:
                    self.setWindowOpacity(prev_opacity)
                    self.setCursor(Qt.CursorShape.OpenHandCursor if self._hovered else Qt.CursorShape.ArrowCursor)
                    self.update()
        return result

    def copy_to_clipboard(self) -> None:
        from i18n import t

        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setPixmap(self._source_pixmap)
            self._show_hud(t("pin_copied", self._lang))

    def trigger_ask_ai(self) -> None:
        self._tip.hide_tip()
        path = self.ensure_saved_path()
        if path is not None:
            self.ask_ai_requested.emit(str(path))

    def trigger_send_to_board(self) -> None:
        self._tip.hide_tip()
        path = self.ensure_saved_path()
        if path is not None:
            self.send_to_board_requested.emit(str(path))
            self.close()

    def save_as_dialog(self) -> None:
        from i18n import t

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"quickask_pin_{ts}.png"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            t("pin_save_title", self._lang),
            default_name,
            "PNG Image (*.png)",
        )
        if not file_path:
            return
        target = Path(file_path)
        if target.suffix.lower() != ".png":
            target = target.with_suffix(".png")
        if self._source_pixmap.save(str(target), "PNG"):
            self._image_path = target
            self._show_hud(t("pin_saved", self._lang, name=target.name), 1400)

    def _get_sharp_cached_pixmap(self, img_rect: QRectF) -> QPixmap:
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))
        pw = max(1, int(round(img_rect.width() * dpr)))
        ph = max(1, int(round(img_rect.height() * dpr)))
        src_w = max(1, self._source_pixmap.width())
        src_h = max(1, self._source_pixmap.height())

        # 安全像素上限：放大超高分辨率时不分配百兆级离屏缓存，直接用源图 SmoothPixmapTransform 绘制
        over_cap = (pw > MAX_CACHE_EDGE) or (ph > MAX_CACHE_EDGE) or (pw * ph > MAX_CACHE_PIXELS)
        if over_cap:
            if pw >= src_w and ph >= src_h:
                self._cached_pix = None
                self._cached_key = (0, 0, 0)
                return self._source_pixmap
            # 超大原图缩小时，按上限等比钳位缓存尺寸
            scale_edge = min(MAX_CACHE_EDGE / pw, MAX_CACHE_EDGE / ph, 1.0)
            scale_area = ((MAX_CACHE_PIXELS / float(pw * ph)) ** 0.5) if (pw * ph > MAX_CACHE_PIXELS) else 1.0
            k = min(scale_edge, scale_area)
            pw = max(1, int(round(pw * k)))
            ph = max(1, int(round(ph * k)))

        key = (pw, ph, self._transform_ver)
        if self._cached_pix is None or self._cached_key != key:
            scaled = self._source_pixmap.scaled(pw, ph, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            scaled.setDevicePixelRatio(dpr)
            self._cached_pix = scaled
            self._cached_key = key
        return self._cached_pix

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        img = self._image_rect()
        radius = 4.0

        # 连续滚轮缩放阶段：跳过耗时的多层投影与平滑重采样，单帧 <3ms 极致跟手；停稳 110ms 自动高清精绘并缓存
        if self._fast_scaling:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(4, 6, 12, 34))
            painter.drawRect(img.adjusted(-1.5, -1.0, 1.5, 2.5))
            painter.drawPixmap(img, self._source_pixmap, QRectF(self._source_pixmap.rect()))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(248, 250, 252, 160), 1.0))
            painter.drawRect(img.adjusted(0.5, 0.5, -0.5, -0.5))
        else:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

            # 1. 柔和偏移投影
            painter.setPen(Qt.PenStyle.NoPen)
            for spread, y_off, alpha in ((6.0, 3.0, 14), (3.2, 1.6, 24), (1.4, 0.8, 36)):
                painter.setBrush(QColor(4, 6, 12, alpha))
                painter.drawRoundedRect(
                    img.adjusted(-spread, -spread + y_off, spread, spread + y_off),
                    radius + spread * 0.35,
                    radius + spread * 0.35,
                )

            # 2. 从高清缓存直接贴图（指定源/目标矩形消除非整数 DPI 亚像素缝隙，零拉伸）
            cached = self._get_sharp_cached_pixmap(img)
            clip_path = QPainterPath()
            clip_path.addRoundedRect(img, radius, radius)
            painter.save()
            painter.setClipPath(clip_path)
            painter.drawPixmap(img, cached, QRectF(cached.rect()))
            painter.restore()

            # 3. 1px 极简发丝收边
            border_color = QColor(248, 250, 252, 160) if self._hovered else QColor(255, 255, 255, 48)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(border_color, 1.0))
            painter.drawRoundedRect(img.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        # 4. 悬停时右上角平滑浮现单一紧凑微胶囊浮岛（缩放中隐藏避免闪烁；仅当前悬停按键滑行高亮）
        drawn_capsule = QRectF()
        eff_cap_alpha = self._capsule_alpha
        if self._hovered and eff_cap_alpha < 0.02 and not self._ui_anim_timer.isActive():
            eff_cap_alpha = 1.0
        if eff_cap_alpha > 0.01 and not self._fast_scaling:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            capsule, btns = self._overlay_capsule_and_buttons()
            if not capsule.isNull():
                drawn_capsule = capsule
                painter.save()
                painter.setOpacity(max(0.0, min(1.0, eff_cap_alpha)))
                if eff_cap_alpha < 0.995:
                    painter.translate(0.0, (1.0 - eff_cap_alpha) * -3.0)
                if self._is_light:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(15, 23, 42, 26))
                    painter.drawRoundedRect(capsule.adjusted(0.0, 1.2, 0.0, 2.2), 9.5, 9.5)
                    painter.setPen(QPen(QColor(15, 23, 42, 34), 1.0))
                    painter.setBrush(QColor(253, 254, 255, 244))
                    cap_hi = QColor(255, 255, 255, 220)
                    sep_col = QColor(15, 23, 42, 24)
                else:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(0, 0, 0, 88))
                    painter.drawRoundedRect(capsule.adjusted(0.0, 1.2, 0.0, 2.2), 9.5, 9.5)
                    painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
                    painter.setBrush(QColor(18, 21, 28, 232))
                    cap_hi = QColor(255, 255, 255, 30)
                    sep_col = QColor(255, 255, 255, 24)
                painter.drawRoundedRect(capsule, 9.0, 9.0)
                # 液态玻璃顶部 1px 发丝高光
                painter.setPen(QPen(cap_hi, 1.0))
                painter.drawLine(
                    QPointF(capsule.left() + 9.0, capsule.top() + 1.0),
                    QPointF(capsule.right() - 9.0, capsule.top() + 1.0),
                )

                # 先绘制常驻态底板（ask 主按钮 + pin 置顶强调态 + close 前分组分隔线）
                btn_r = 6.0
                for kind, rect in btns:
                    active = kind == self._hover_btn
                    painter.setPen(Qt.PenStyle.NoPen)
                    if kind == "close" and len(btns) > 2:
                        sep_x = rect.left() - 4.0
                        painter.setPen(QPen(sep_col, 1.0))
                        painter.drawLine(
                            QPointF(sep_x, capsule.top() + 6.5),
                            QPointF(sep_x, capsule.bottom() - 6.5),
                        )
                        painter.setPen(Qt.PenStyle.NoPen)
                    if kind == "ask":
                        bg = (
                            (QColor("#0B1120") if active else QColor("#14171F"))
                            if self._is_light
                            else (QColor("#FFFFFF") if active else QColor("#F2F4F8"))
                        )
                        painter.setBrush(bg)
                        painter.drawRoundedRect(rect, btn_r, btn_r)
                    elif kind == "pin" and self._always_on_top:
                        if self._is_light:
                            painter.setBrush(QColor(2, 132, 199, 28))
                            painter.setPen(QPen(QColor(2, 132, 199, 82), 0.9))
                        else:
                            painter.setBrush(QColor(56, 189, 248, 38))
                            painter.setPen(QPen(QColor(125, 211, 252, 92), 0.9))
                        painter.drawRoundedRect(rect.adjusted(0.4, 0.4, -0.4, -0.4), btn_r, btn_r)

                # 连续滑动悬停高亮胶囊（非 ask 主按钮间丝滑跟随，只亮悬停的那一颗）
                if self._pill_opacity > 0.01 and not self._pill_rect.isNull():
                    base_h = QColor(15, 23, 42, 18) if self._is_light else QColor(255, 255, 255, 26)
                    danger_h = QColor(220, 38, 38, 224) if self._is_light else QColor(239, 68, 68, 210)
                    d = max(0.0, min(1.0, self._pill_danger))
                    rr = round(base_h.red() + (danger_h.red() - base_h.red()) * d)
                    gg = round(base_h.green() + (danger_h.green() - base_h.green()) * d)
                    bb = round(base_h.blue() + (danger_h.blue() - base_h.blue()) * d)
                    aa = round((base_h.alpha() + (danger_h.alpha() - base_h.alpha()) * d) * self._pill_opacity)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(rr, gg, bb, aa))
                    painter.drawRoundedRect(self._pill_rect, btn_r, btn_r)

                for kind, rect in btns:
                    active = kind == self._hover_btn
                    if kind == "ask":
                        fg = QColor("#FFFFFF") if self._is_light else QColor("#0D0E12")
                    elif kind == "pin":
                        if self._is_light:
                            fg = QColor("#0369A1") if self._always_on_top else (QColor("#111827") if active else QColor("#526075"))
                        else:
                            fg = QColor("#7DD3FC") if self._always_on_top else (QColor("#F1F4F9") if active else QColor("#9AA4B8"))
                    elif kind == "close":
                        fg = QColor("#FFFFFF") if active else (QColor("#526075") if self._is_light else QColor("#9AA4B8"))
                    else:
                        fg = (
                            (QColor("#111827") if active else QColor("#526075"))
                            if self._is_light
                            else (QColor("#F1F4F9") if active else QColor("#9AA4B8"))
                        )
                    sc = self._btn_scales.get(kind, 1.0)
                    painter.save()
                    if abs(sc - 1.0) > 0.002:
                        cx, cy = rect.center().x(), rect.center().y()
                        painter.translate(cx, cy)
                        painter.scale(sc, sc)
                        painter.translate(-cx, -cy)
                    icon_box = QRectF(rect.center().x() - 6.5, rect.center().y() - 6.5, 13.0, 13.0)
                    draw_compact_icon(painter, kind, icon_box, fg)
                    painter.restore()
                painter.restore()

        # 5. 左下角紧凑等宽状态微胶囊（左右留白 = 2 × 上下留白，且避让右上角浮岛）
        if self._hud_text:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            font = QFont("Consolas", 8)
            font.setStyleHint(QFont.StyleHint.Monospace)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(self._hud_text) + 16
            th = fm.height() + 8
            pill = QRectF(img.left() + 8.0, img.bottom() - th - 6.0, tw, th)
            if (
                pill.right() < img.right() - 6.0
                and pill.top() > img.top() + 6.0
                and (drawn_capsule.isNull() or not pill.intersects(drawn_capsule))
            ):
                if self._is_light:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(15, 23, 42, 22))
                    painter.drawRoundedRect(pill.adjusted(0.0, 1.0, 0.0, 1.6), 5.5, 5.5)
                    painter.setPen(QPen(QColor(15, 23, 42, 34), 0.9))
                    painter.setBrush(QColor(253, 254, 255, 240))
                    painter.drawRoundedRect(pill, 5.0, 5.0)
                    painter.setPen(QColor("#1E293B"))
                else:
                    painter.setPen(QPen(QColor(255, 255, 255, 28), 0.9))
                    painter.setBrush(QColor(16, 18, 24, 220))
                    painter.drawRoundedRect(pill, 5.0, 5.0)
                    painter.setPen(QColor("#E2E8F0"))
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, self._hud_text)

    def _update_capsule_region(self) -> None:
        capsule, _ = self._overlay_capsule_and_buttons()
        if not capsule.isNull():
            self.update(capsule.adjusted(-10.0, -10.0, 10.0, 10.0).toAlignedRect())
        else:
            self.update()

    def _start_ui_anim(self) -> None:
        if not self._ui_anim_timer.isActive():
            self._ui_anim_timer.start()

    def _step_ui_anim(self) -> None:
        active = False
        target_cap = 1.0 if self._hovered else 0.0
        if abs(self._capsule_alpha - target_cap) > 0.01:
            self._capsule_alpha += (target_cap - self._capsule_alpha) * 0.28
            active = True
        else:
            self._capsule_alpha = target_cap

        _, btns = self._overlay_capsule_and_buttons()
        btn_map = dict(btns)
        pill_target = btn_map.get(self._hover_btn) if (self._hover_btn and self._hover_btn != "ask") else None
        target_op = 1.0 if pill_target is not None else 0.0
        target_danger = 1.0 if self._hover_btn == "close" else 0.0

        if pill_target is not None:
            if self._pill_rect.isNull() or self._pill_opacity < 0.04:
                self._pill_rect = QRectF(pill_target)
            else:
                nx = self._pill_rect.x() + (pill_target.x() - self._pill_rect.x()) * 0.34
                ny = self._pill_rect.y() + (pill_target.y() - self._pill_rect.y()) * 0.34
                nw = self._pill_rect.width() + (pill_target.width() - self._pill_rect.width()) * 0.34
                nh = self._pill_rect.height() + (pill_target.height() - self._pill_rect.height()) * 0.34
                if abs(nx - pill_target.x()) > 0.2 or abs(ny - pill_target.y()) > 0.2:
                    self._pill_rect = QRectF(nx, ny, nw, nh)
                    active = True
                else:
                    self._pill_rect = QRectF(pill_target)

        if abs(self._pill_opacity - target_op) > 0.01:
            self._pill_opacity += (target_op - self._pill_opacity) * 0.28
            active = True
        else:
            self._pill_opacity = target_op

        if abs(self._pill_danger - target_danger) > 0.01:
            self._pill_danger += (target_danger - self._pill_danger) * 0.28
            active = True
        else:
            self._pill_danger = target_danger

        for k in ("ask", "board", "pin", "close"):
            if k == self._pressed_btn:
                t_sc = 0.92
            elif k == self._hover_btn:
                t_sc = 1.03
            else:
                t_sc = 1.0
            cur = self._btn_scales.get(k, 1.0)
            if abs(cur - t_sc) > 0.004:
                self._btn_scales[k] = cur + (t_sc - cur) * 0.34
                active = True
            else:
                self._btn_scales[k] = t_sc

        self._update_capsule_region()
        if not active:
            self._ui_anim_timer.stop()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._start_ui_anim()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._hover_btn = ""
        self._pressed_btn = ""
        if not self._drag_out_active:
            self._drag_out_pending = False
        self._tip.hide_tip()
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._start_ui_anim()
        self.update()
        super().leaveEvent(event)

    def focusOutEvent(self, event) -> None:
        if not self._drag_out_active:
            self._drag_out_pending = False
            self._dragging = False
            self._pressed_btn = ""
        super().focusOutEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            hit, _ = self._hit_overlay_button(pos)
            if hit:
                self._tip.hide_tip()
                self._pressed_btn = hit
                self._btn_scales[hit] = 0.92
                self._start_ui_anim()
                event.accept()
                return
            self._tip.hide_tip()
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self._drag_out_pending = True
                self._drag_out_start_pos = QPoint(pos)
                self._dragging = False
                self.raise_()
                event.accept()
                return
            self._drag_out_pending = False
            self._dragging = True
            self._drag_start_global = event.globalPosition().toPoint()
            self._drag_start_win = self.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.raise_()
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._tip.hide_tip()
            self.close()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        if self._drag_out_pending:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                self._drag_out_pending = False
                return
            threshold = max(4, int(QApplication.startDragDistance() or 4))
            if (pos - self._drag_out_start_pos).manhattanLength() >= threshold:
                self.start_external_drag()
            event.accept()
            return
        if self._dragging:
            delta = event.globalPosition().toPoint() - self._drag_start_global
            self.move(self._drag_start_win + delta)
            event.accept()
            return
        hit, hit_rect = self._hit_overlay_button(pos)
        changed = hit != self._hover_btn
        if changed:
            self._hover_btn = hit
            self._start_ui_anim()
            self._update_capsule_region()
        if hit and hit_rect is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if changed:
                from i18n import t

                tip_keys = {
                    "ask": "pin_ask_ai",
                    "board": "pin_send_board",
                    "pin": "pin_always_on_top",
                    "close": "pin_close",
                }
                label = t(tip_keys[hit], self._lang)
                tl = self.mapToGlobal(hit_rect.topLeft().toPoint())
                self._tip.request_show(
                    QRect(tl, hit_rect.size().toSize()),
                    label,
                    self._BTN_SHORTCUTS.get(hit, ""),
                    instant=False,
                )
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._tip.hide_tip()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._pressed_btn:
            btn = self._pressed_btn
            self._pressed_btn = ""
            self._start_ui_anim()
            hit, _ = self._hit_overlay_button(event.position().toPoint())
            if hit == btn:
                if btn == "ask":
                    self.trigger_ask_ai()
                elif btn == "board":
                    self.trigger_send_to_board()
                elif btn == "pin":
                    self.set_always_on_top(not self._always_on_top, show_hud=True)
                elif btn == "close":
                    self.close()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drag_out_pending:
            self._drag_out_pending = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        hit, _ = self._hit_overlay_button(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and not hit:
            if abs(self._scale - 1.0) > 0.02:
                self.set_scale(1.0)
            elif abs(self._last_non_one_scale - 1.0) > 0.02:
                self.set_scale(self._last_non_one_scale)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        steps = float(delta) / 120.0
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_pin_opacity(self._opacity + steps * 0.08)
        else:
            self._tip.hide_tip()
            base = self._pending_scale if self._pending_scale is not None else self._scale
            target = clamp_pin_scale(base * (1.10 ** steps))
            self._pending_scale = target
            self._pending_anchor_global = event.globalPosition().toPoint()
            if not self._wheel_timer.isActive():
                # 首帧 0ms 立即响应，后续 16ms 内涌入的事件自动合并为一帧（≤60fps 零堵车）
                self._flush_pending_scale()
                self._wheel_timer.start()
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self._drag_out_pending = False
            self._tip.hide_tip()
            self.close()
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.trigger_ask_ai()
            return
        if key == Qt.Key.Key_1:
            self.set_scale(1.0)
            return
        if key == Qt.Key.Key_R:
            self.rotate_cw(90)
            return
        if key == Qt.Key.Key_H:
            self.toggle_flip_h()
            return
        if key == Qt.Key.Key_V:
            self.toggle_flip_v()
            return
        if key == Qt.Key.Key_P:
            self.set_always_on_top(not self._always_on_top, show_hud=True)
            return
        if key == Qt.Key.Key_C and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.copy_to_clipboard()
            return
        super().keyPressEvent(event)

    def build_context_menu(self) -> CompactContextMenu:
        from i18n import t

        opacity_segments = [
            (f"{pct}", abs(self._opacity - pct / 100.0) < 0.08, (lambda v=pct / 100.0: self.set_pin_opacity(v)))
            for pct in (100, 80, 60, 40)
        ]
        rows = [
            MenuRowSpec("action", t("pin_ask_ai", self._lang), icon="ask", shortcut="Enter", accent=True, callback=self.trigger_ask_ai),
            MenuRowSpec("action", t("pin_send_board", self._lang), icon="board", callback=self.trigger_send_to_board),
            MenuRowSpec("separator"),
            MenuRowSpec("action", t("pin_copy", self._lang), icon="copy", shortcut="Ctrl+C", callback=self.copy_to_clipboard),
            MenuRowSpec("action", t("pin_save_as", self._lang), icon="save", callback=self.save_as_dialog),
            MenuRowSpec("separator"),
            MenuRowSpec("action", t("board_rotate_cw", self._lang), icon="rotate", shortcut="R", callback=lambda: self.rotate_cw(90)),
            MenuRowSpec("action", t("board_flip_h", self._lang), icon="flip_h", shortcut="H", callback=self.toggle_flip_h),
            MenuRowSpec("action", t("board_flip_v", self._lang), icon="flip_v", shortcut="V", callback=self.toggle_flip_v),
            MenuRowSpec("action", t("pin_reset_size", self._lang), icon="reset", shortcut="1", callback=lambda: self.set_scale(1.0)),
            MenuRowSpec("separator"),
            MenuRowSpec(
                "toggle",
                t("pin_always_on_top", self._lang),
                icon="pin",
                shortcut="P",
                checked=self._always_on_top,
                callback=lambda: self.set_always_on_top(not self._always_on_top),
            ),
            MenuRowSpec("segments", t("pin_opacity", self._lang), icon="opacity", segments=opacity_segments),
            MenuRowSpec("separator"),
            MenuRowSpec("action", t("pin_close", self._lang), icon="close", shortcut="Esc", danger=True, callback=self.close),
        ]
        return CompactContextMenu(rows, is_light=self._is_light)

    def _close_active_menu(self) -> None:
        menu = self._active_menu
        self._active_menu = None
        if menu is not None and not _is_qt_deleted(menu):
            try:
                menu.close()
                QApplication.sendPostedEvents(menu, QEvent.Type.DeferredDelete)
            except RuntimeError:
                pass

    def contextMenuEvent(self, event) -> None:
        self._tip.hide_tip()
        self._close_active_menu()
        menu = self.build_context_menu()
        self._active_menu = menu

        def _clear_ref(_obj=None, target=menu) -> None:
            if not _is_qt_deleted(self) and self._active_menu is target:
                self._active_menu = None

        try:
            menu.destroyed.connect(_clear_ref)
        except Exception:
            pass
        menu.popup_at(event.globalPos())

    def closeEvent(self, event) -> None:
        self._hud_timer.stop()
        self._wheel_timer.stop()
        self._sharp_timer.stop()
        self._pending_scale = None
        self._pending_anchor_global = None
        self._close_active_menu()
        if not _is_qt_deleted(self._tip):
            try:
                self._tip.hide_tip()
                self._tip.close()
                self._tip.deleteLater()
            except RuntimeError:
                pass
        self.closed.emit(self)
        super().closeEvent(event)


class PinManager(QObject):
    """统一管理所有打开的单图悬浮贴屏窗，并桥接 AI 提问与参考图画板信号。"""

    ask_ai_requested = pyqtSignal(list)
    send_to_board_requested = pyqtSignal(str)

    def __init__(self, *, lang: str = "zh", is_light: bool = False, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._lang = "en" if lang == "en" else "zh"
        self._is_light = bool(is_light)
        self._windows: List[PinnedImageWindow] = []

    @property
    def active_windows(self) -> Tuple[PinnedImageWindow, ...]:
        return tuple(self._windows)

    def create_pin_from_path(
        self,
        image_path: str | Path,
        anchor: Optional[QPoint] = None,
        *,
        source_dpr: Optional[float] = None,
        show: bool = True,
    ) -> Optional[PinnedImageWindow]:
        path = Path(image_path)
        pix = QPixmap(str(path))
        if pix.isNull():
            return None
        return self.create_pin_from_pixmap(
            pix,
            image_path=path,
            anchor=anchor,
            source_dpr=source_dpr,
            show=show,
        )

    def create_pin_from_pixmap(
        self,
        pixmap: QPixmap,
        *,
        image_path: Optional[Path] = None,
        anchor: Optional[QPoint] = None,
        source_dpr: Optional[float] = None,
        show: bool = True,
    ) -> Optional[PinnedImageWindow]:
        if pixmap.isNull():
            return None
        win = PinnedImageWindow(
            pixmap,
            image_path=image_path,
            anchor=anchor,
            source_dpr=source_dpr,
            lang=self._lang,
            is_light=self._is_light,
        )
        win.ask_ai_requested.connect(lambda p: self.ask_ai_requested.emit([p]))
        win.send_to_board_requested.connect(self.send_to_board_requested.emit)
        win.closed.connect(self._on_window_closed)
        self._windows.append(win)
        if show:
            win.show()
            win.raise_()
        return win

    def _on_window_closed(self, win: object) -> None:
        self._windows = [w for w in self._windows if w is not win]

    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "zh"
        for win in list(self._windows):
            win.set_language(self._lang)

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        for win in list(self._windows):
            win.set_theme(self._is_light)

    def close_all(self) -> None:
        for win in list(self._windows):
            try:
                win.close()
            except Exception:
                pass
        self._windows.clear()
        try:
            from platform_utils import cleanup_old_temp_files

            pins_dir = Path(tempfile.gettempdir()) / "QuickAsk" / "pins"
            cleanup_old_temp_files(pins_dir, ("*.png",), retention_days=7)
        except Exception:
            pass
