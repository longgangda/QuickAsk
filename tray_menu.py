# -*- coding: utf-8 -*-
"""QuickAsk Windows 11 Fluent Design 风格自定义托盘弹出菜单。

特点：
- 零额外浏览器进程开销，纯 PyQt5 高 DPI 抗锯齿矢量绘图，毫秒级弹出；
- 圆角深炭灰半透明卡片（#1E2025）+ 1px 微亮发丝描边 + 柔和多层扩散阴影；
- 紧凑顶栏：最左上角圆角齿轮设置按钮（悬停高亮 + 深色 Tooltip）+ 右侧轻量 QuickAsk 标识；
- 16px 统一线性矢量图标、右对齐低对比度快捷键微胶囊、平滑悬停过渡与柔和警示红退出项；
- 智能避让任务栏与屏幕边缘（支持多显示器），支持外部点击与键盘 Up/Down/Enter/Esc 操作。
"""

from __future__ import annotations

import math
import os
from typing import List, Optional, Tuple

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from pin_window import InstantHoverTip
from ui_corners import nested_radius, smooth_rect

# 阴影外扩留白与卡片核心视觉参数
SHADOW_PAD = 14
CARD_RADIUS = 11.0
CARD_WIDTH = 256
CARD_PAD_X = 7
CARD_PAD_Y = 7
HEADER_HEIGHT = 32
ITEM_HEIGHT = 35
ITEM_RADIUS = nested_radius(CARD_RADIUS, CARD_PAD_X)
ICON_SIZE = 16


def _lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    """线性插值两个 RGBA 颜色，用于悬停平滑过渡。"""
    k = max(0.0, min(1.0, float(t)))
    return QColor(
        round(c1.red() + (c2.red() - c1.red()) * k),
        round(c1.green() + (c2.green() - c1.green()) * k),
        round(c1.blue() + (c2.blue() - c1.blue()) * k),
        round(c1.alpha() + (c2.alpha() - c1.alpha()) * k),
    )


def compute_tray_menu_position(
    anchor: Tuple[int, int],
    card_size: Tuple[int, int],
    avail_rect: Tuple[int, int, int, int],
    *,
    shadow_pad: int = SHADOW_PAD,
    margin: int = 8,
    gap: int = 6,
) -> Tuple[int, int]:
    """计算托盘弹出菜单顶层窗口左上角坐标，确保可见卡片自动避开任务栏与屏幕边缘。

    参数：
    - anchor: 触发点全局坐标 (ax, ay)
    - card_size: 可见圆角卡片的逻辑尺寸 (card_w, card_h)（不含外部阴影留白）
    - avail_rect: 目标屏幕可用区域 (left, top, width, height)（已扣除任务栏）
    - shadow_pad: 四周阴影留白像素
    - margin: 卡片距离屏幕可用边界的最小留白像素
    - gap: 卡片边缘与触发点之间的间距

    返回：
    - 顶层窗口 move(x, y) 使用的左上角坐标（已扣除 shadow_pad）
    """
    ax, ay = int(anchor[0]), int(anchor[1])
    cw, ch = int(card_size[0]), int(card_size[1])
    al, at, aw, ah = (int(avail_rect[0]), int(avail_rect[1]), int(avail_rect[2]), int(avail_rect[3]))
    ar = al + aw
    ab = at + ah

    # 水平方向：若右侧空间足够则左缘对齐点击点偏左少许，否则向左侧展开，最后严格夹紧到可用区内
    if ax + cw + margin <= ar:
        card_x = ax - 12
    else:
        card_x = ax - cw + 12

    min_x = al + margin
    max_x = max(min_x, ar - cw - margin)
    card_x = max(min_x, min(card_x, max_x))

    # 垂直方向：默认优先向上弹出（契合 Windows 底部任务栏托盘），若上方空间不足则向下弹出
    mid_y = at + ah // 2
    if ay >= mid_y:
        card_y = ay - ch - gap
        if card_y < at + margin and ay + gap + ch + margin <= ab:
            card_y = ay + gap
    else:
        card_y = ay + gap
        if card_y + ch + margin > ab and ay - ch - gap >= at + margin:
            card_y = ay - ch - gap

    min_y = at + margin
    max_y = max(min_y, ab - ch - margin)
    card_y = max(min_y, min(card_y, max_y))

    return card_x - shadow_pad, card_y - shadow_pad


def _draw_linear_icon(painter: QPainter, kind: str, rect: QRectF, color: QColor) -> None:
    """绘制 16px 统一线性矢量图标（抗锯齿圆角笔触，高 DPI 零发虚）。"""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(color, 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    cx = rect.center().x()
    cy = rect.center().y()
    s = min(rect.width(), rect.height()) / 16.0

    def p(x: float, y: float) -> QPointF:
        return QPointF(rect.left() + x * s, rect.top() + y * s)

    if kind == "settings":
        # 精致线性齿轮：中心环 + 8 齿外轮廓
        inner_r = 2.4 * s
        outer_r = 4.9 * s
        tooth_r = 6.5 * s
        painter.drawEllipse(QPointF(cx, cy), inner_r, inner_r)
        painter.drawEllipse(QPointF(cx, cy), outer_r, outer_r)
        for i in range(8):
            angle = i * (math.pi / 4.0)
            p1 = QPointF(cx + math.cos(angle) * outer_r, cy + math.sin(angle) * outer_r)
            p2 = QPointF(cx + math.cos(angle) * tooth_r, cy + math.sin(angle) * tooth_r)
            painter.drawLine(p1, p2)

    elif kind == "window":
        # 悬浮提问窗：圆角外框 + 顶栏分隔 + 对话消息短线
        box = QRectF(rect.left() + 1.8 * s, rect.top() + 2.3 * s, 12.4 * s, 11.4 * s)
        painter.drawPath(smooth_rect(box, 2.5 * s))
        painter.drawLine(p(2.2, 5.7), p(13.8, 5.7))
        painter.drawLine(p(4.6, 8.8), p(9.6, 8.8))
        painter.drawLine(p(4.6, 11.2), p(7.8, 11.2))

    elif kind == "crop":
        # 框选截屏：四角取景框 + 中心细十字准星
        L = 2.1
        R = 13.9
        T = 2.1
        B = 13.9
        arm = 3.2
        # 左上
        painter.drawLine(p(L, T + arm), p(L, T))
        painter.drawLine(p(L, T), p(L + arm, T))
        # 右上
        painter.drawLine(p(R - arm, T), p(R, T))
        painter.drawLine(p(R, T), p(R, T + arm))
        # 左下
        painter.drawLine(p(L, B - arm), p(L, B))
        painter.drawLine(p(L, B), p(L + arm, B))
        # 右下
        painter.drawLine(p(R - arm, B), p(R, B))
        painter.drawLine(p(R, B), p(R, B - arm))
        # 中心细准星
        painter.drawLine(p(8.0, 5.6), p(8.0, 10.4))
        painter.drawLine(p(5.6, 8.0), p(10.4, 8.0))

    elif kind == "video":
        painter.drawLine(p(4, 2), p(13, 8))
        painter.drawLine(p(13, 8), p(4, 14))
        painter.drawLine(p(4, 14), p(4, 2))
    elif kind == "board":
        # 参考图画板：四格拼贴参考图轮廓
        painter.drawPath(smooth_rect(QRectF(rect.left() + 2.0 * s, rect.top() + 2.3 * s, 5.1 * s, 6.0 * s), 1.3 * s))
        painter.drawPath(smooth_rect(QRectF(rect.left() + 8.9 * s, rect.top() + 2.3 * s, 5.1 * s, 3.9 * s), 1.3 * s))
        painter.drawPath(smooth_rect(QRectF(rect.left() + 2.0 * s, rect.top() + 10.1 * s, 5.1 * s, 3.6 * s), 1.2 * s))
        painter.drawPath(smooth_rect(QRectF(rect.left() + 8.9 * s, rect.top() + 8.0 * s, 5.1 * s, 5.7 * s), 1.3 * s))

    elif kind == "folder":
        # 打开截图目录：现代圆润线性文件夹轮廓
        path = QPainterPath()
        path.moveTo(p(2.0, 4.3))
        path.quadTo(p(2.0, 3.0), p(3.3, 3.0))
        path.lineTo(p(6.1, 3.0))
        path.lineTo(p(7.5, 4.6))
        path.lineTo(p(12.7, 4.6))
        path.quadTo(p(14.0, 4.6), p(14.0, 5.9))
        path.lineTo(p(14.0, 11.7))
        path.quadTo(p(14.0, 13.0), p(12.7, 13.0))
        path.lineTo(p(3.3, 13.0))
        path.quadTo(p(2.0, 13.0), p(2.0, 11.7))
        path.closeSubpath()
        painter.drawPath(path)

    elif kind == "power":
        # 退出 QuickAsk：顶部缺口圆环 + 垂直竖线
        arc_rect = QRectF(rect.left() + 2.5 * s, rect.top() + 3.0 * s, 11.0 * s, 11.0 * s)
        # Qt 角度单位为 1/16 度，0 度在 3 点钟方向，逆时针为正；从 130° 画 280° 到 50°
        painter.drawArc(arc_rect, 130 * 16, 280 * 16)
        painter.drawLine(p(8.0, 1.9), p(8.0, 7.6))

    painter.restore()


class _HairlineDivider(QWidget):
    """1px 细腻发丝分隔线（自适应深浅主题）。"""

    def __init__(self, parent: Optional[QWidget] = None, *, is_light: bool = False) -> None:
        super().__init__(parent)
        self._is_light = bool(is_light)
        self.setFixedHeight(9)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        y = self.height() // 2
        col = QColor(15, 23, 42, 18) if self._is_light else QColor(255, 255, 255, 19)
        painter.setPen(QPen(col, 1))
        painter.drawLine(6, y, self.width() - 6, y)


class _HeaderIconButton(QWidget):
    """顶栏左上角圆角齿轮设置按钮（支持平滑悬停高亮、按压微缩、Tooltip 与深浅主题）。"""

    clicked = pyqtSignal()

    def __init__(self, tooltip: str = "设置", parent: Optional[QWidget] = None, *, is_light: bool = False) -> None:
        super().__init__(parent)
        self._is_light = bool(is_light)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self._tip = InstantHoverTip(is_light=is_light, owner=self)
        self.setMouseTracking(True)

        self._hover_progress = 0.0
        self._pressed = False
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            anchor = QRect(self.mapToGlobal(QPoint()), self.size())
            self._tip.request_show(anchor, self.toolTip(), instant=True)
            return True
        return super().event(event)

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self._tip.set_theme(self._is_light)
        self.update()

    def _on_anim_value(self, value) -> None:
        self._hover_progress = float(value)
        self.update()

    def set_hovered_visual(self, hovered: bool, immediate: bool = False) -> None:
        target = 1.0 if hovered else 0.0
        self._anim.stop()
        if immediate:
            self._hover_progress = target
            self.update()
            return
        self._anim.setStartValue(self._hover_progress)
        self._anim.setEndValue(target)
        self._anim.start()

    def enterEvent(self, event) -> None:
        self.set_hovered_visual(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._pressed = False
        self.set_hovered_visual(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self.update()
        if was_pressed and event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        t = self._hover_progress
        if self._pressed:
            cx, cy = self.width() / 2.0, self.height() / 2.0
            painter.translate(cx, cy)
            painter.scale(0.96, 0.96)
            painter.translate(-cx, -cy)

        # 圆角悬停底色与极淡微边框（深浅双主题精细明度阶梯）
        if self._is_light:
            bg_alpha = round(22 if self._pressed else 14 * t)
            if bg_alpha > 0:
                rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
                painter.setBrush(QColor(15, 23, 42, bg_alpha))
                painter.setPen(QPen(QColor(15, 23, 42, round(18 * t)), 1.0))
                painter.drawPath(smooth_rect(rect, nested_radius(CARD_RADIUS, CARD_PAD_Y + 3) - 0.5))
            icon_color = _lerp_color(QColor(71, 85, 105, 215), QColor(15, 23, 42, 255), t)
        else:
            bg_alpha = round(32 if self._pressed else 24 * t)
            if bg_alpha > 0:
                rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
                painter.setBrush(QColor(255, 255, 255, bg_alpha))
                painter.setPen(QPen(QColor(255, 255, 255, round(18 * t)), 1.0))
                painter.drawPath(smooth_rect(rect, nested_radius(CARD_RADIUS, CARD_PAD_Y + 3) - 0.5))
            icon_color = _lerp_color(QColor(186, 194, 208, 215), QColor(248, 250, 252, 255), t)
        icon_rect = QRectF((self.width() - 15.0) / 2.0, (self.height() - 15.0) / 2.0, 15.0, 15.0)
        _draw_linear_icon(painter, "settings", icon_rect, icon_color)


class _FluentMenuItem(QWidget):
    """Fluent Design 单行菜单项（16px 线性图标 + 主文案 + 右对齐快捷键微胶囊 + 平滑悬停）。"""

    clicked = pyqtSignal()
    hovered = pyqtSignal(object)

    def __init__(
        self,
        *,
        icon_kind: str,
        title: str,
        shortcut: str = "",
        danger: bool = False,
        is_light: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.icon_kind = icon_kind
        self.title = title
        self.shortcut = shortcut.strip()
        self.danger = bool(danger)
        self._is_light = bool(is_light)

        self.setFixedHeight(ITEM_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

        self._hover_progress = 0.0
        self._is_active = False
        self._pressed = False

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)

        self._title_font = QFont("Microsoft YaHei UI")
        self._title_font.setPixelSize(13)
        self._title_font.setWeight(QFont.Weight.Normal)

        self._kbd_font = QFont("Consolas")
        self._kbd_font.setStyleHint(QFont.StyleHint.Monospace)
        self._kbd_font.setPixelSize(10)
        self._kbd_font.setWeight(QFont.Weight.Medium)

    def set_shortcut(self, shortcut: str) -> None:
        self.shortcut = (shortcut or "").strip()
        self.update()

    def set_title(self, title: str) -> None:
        self.title = title
        self.update()

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self.update()

    def _on_anim_value(self, value) -> None:
        self._hover_progress = float(value)
        self.update()

    def set_active_visual(self, active: bool, immediate: bool = False) -> None:
        self._is_active = bool(active)
        target = 1.0 if self._is_active else 0.0
        self._anim.stop()
        if immediate:
            self._hover_progress = target
            self.update()
            return
        self._anim.setStartValue(self._hover_progress)
        self._anim.setEndValue(target)
        self._anim.start()

    def enterEvent(self, event) -> None:
        self.hovered.emit(self)
        self.set_active_visual(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._pressed = False
        self.set_active_visual(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self.update()
        if was_pressed and event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        t = self._hover_progress
        w = float(self.width())
        h = float(self.height())

        if self._pressed:
            painter.translate(w / 2.0, h / 2.0)
            painter.scale(0.99, 0.99)
            painter.translate(-w / 2.0, -h / 2.0)

        # 1. 圆角悬停高亮底色（深浅双主题对齐主窗视觉体系）
        row_rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        if self._is_light:
            if self.danger:
                bg_hover = QColor(225, 29, 72, 24 if self._pressed else 18)
                bg_color = _lerp_color(QColor(225, 29, 72, 0), bg_hover, t)
                border_color = _lerp_color(QColor(225, 29, 72, 0), QColor(225, 29, 72, 38), t)
                icon_color = _lerp_color(QColor(100, 116, 139, 225), QColor(220, 38, 38, 255), t)
                text_color = _lerp_color(QColor(51, 65, 85, 240), QColor(185, 28, 28, 255), t)
            else:
                bg_hover = QColor(15, 23, 42, 18 if self._pressed else 12)
                bg_color = _lerp_color(QColor(15, 23, 42, 0), bg_hover, t)
                border_color = _lerp_color(QColor(15, 23, 42, 0), QColor(15, 23, 42, 14), t)
                icon_color = _lerp_color(QColor(71, 85, 105, 220), QColor(15, 23, 42, 255), t)
                text_color = _lerp_color(QColor(30, 41, 59, 245), QColor(15, 23, 42, 255), t)
        elif self.danger:
            bg_hover = QColor(239, 68, 68, 44 if self._pressed else 36)
            bg_color = _lerp_color(QColor(239, 68, 68, 0), bg_hover, t)
            border_color = _lerp_color(QColor(248, 113, 113, 0), QColor(248, 113, 113, 44), t)
            icon_color = _lerp_color(QColor(156, 163, 178, 225), QColor(248, 113, 113, 255), t)
            text_color = _lerp_color(QColor(220, 225, 234, 240), QColor(252, 165, 165, 255), t)
        else:
            bg_hover = QColor(255, 255, 255, 28 if self._pressed else 20)
            bg_color = _lerp_color(QColor(255, 255, 255, 0), bg_hover, t)
            border_color = _lerp_color(QColor(255, 255, 255, 0), QColor(255, 255, 255, 18), t)
            icon_color = _lerp_color(QColor(156, 163, 178, 225), QColor(241, 245, 249, 255), t)
            text_color = _lerp_color(QColor(230, 233, 240, 245), QColor(255, 255, 255, 255), t)

        if bg_color.alpha() > 0:
            painter.setBrush(bg_color)
            painter.setPen(QPen(border_color, 1.0))
            painter.drawPath(smooth_rect(row_rect, ITEM_RADIUS - 0.5))

        # 2. 左侧 16px 线性图标
        icon_x = 10.0
        icon_y = (h - ICON_SIZE) / 2.0
        _draw_linear_icon(painter, self.icon_kind, QRectF(icon_x, icon_y, ICON_SIZE, ICON_SIZE), icon_color)

        # 3. 右侧低对比度快捷键微胶囊（如有）
        right_edge = w - 9.0
        if self.shortcut:
            painter.setFont(self._kbd_font)
            fm_kbd = QFontMetrics(self._kbd_font)
            kbd_w = fm_kbd.horizontalAdvance(self.shortcut)
            pill_w = kbd_w + 14.0
            pill_h = 20.0
            pill_x = right_edge - pill_w
            pill_y = (h - pill_h) / 2.0
            pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)

            if self._is_light:
                pill_bg = _lerp_color(QColor(15, 23, 42, 9), QColor(15, 23, 42, 16), t)
                pill_border = _lerp_color(QColor(15, 23, 42, 22), QColor(15, 23, 42, 34), t)
                pill_fg = _lerp_color(QColor(71, 85, 105, 210), QColor(15, 23, 42, 240), t)
            else:
                pill_bg = _lerp_color(QColor(255, 255, 255, 13), QColor(255, 255, 255, 24), t)
                pill_border = _lerp_color(QColor(255, 255, 255, 20), QColor(255, 255, 255, 34), t)
                pill_fg = _lerp_color(QColor(186, 194, 208, 175), QColor(236, 242, 249, 235), t)

            painter.setBrush(pill_bg)
            painter.setPen(QPen(pill_border, 1.0))
            painter.drawPath(smooth_rect(pill_rect, nested_radius(ITEM_RADIUS, pill_y - 0.5) - 0.5))

            painter.setPen(pill_fg)
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, self.shortcut)
            text_right = pill_x - 8.0
        else:
            text_right = right_edge

        # 4. 左侧主文案（垂直居中、左对齐）
        text_left = icon_x + ICON_SIZE + 10.0
        text_rect = QRectF(text_left, 0.0, max(10.0, text_right - text_left), h)
        painter.setFont(self._title_font)
        painter.setPen(text_color)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.title)


class _TrayHeaderBar(QWidget):
    """托盘菜单紧凑顶栏：最左上角设置齿轮按钮 + 右侧轻量化 QuickAsk 状态标识。"""

    settings_clicked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None, *, is_light: bool = False) -> None:
        super().__init__(parent)
        self._is_light = bool(is_light)
        self.setFixedHeight(HEADER_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QHBoxLayout(self)
        # 按钮宽 26px，左 margin=5px 时图标中轴正好落在 x=18，与下方菜单项 16px 图标中轴严丝合缝对齐
        layout.setContentsMargins(5, 3, 8, 3)
        layout.setSpacing(6)

        self.btn_settings = _HeaderIconButton("设置", self, is_light=self._is_light)
        self.btn_settings.clicked.connect(self.settings_clicked.emit)
        layout.addWidget(self.btn_settings, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)

        self._brand_font = QFont("Segoe UI")
        self._brand_font.setPixelSize(12)
        self._brand_font.setWeight(QFont.Weight.DemiBold)

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self.btn_settings.set_theme(self._is_light)
        self.update()

    def set_settings_tooltip(self, tooltip: str) -> None:
        self.btn_settings.setToolTip(tooltip)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # 右侧轻量化 QuickAsk 标题 + 翡翠绿柔和在线微点
        painter.setFont(self._brand_font)
        fm = QFontMetrics(self._brand_font)
        label = "QuickAsk"
        tw = fm.horizontalAdvance(label)
        right_pad = 9.0
        text_x = self.width() - right_pad - tw
        text_rect = QRectF(text_x, 0.0, tw + 2.0, float(self.height()))

        brand_col = QColor(51, 65, 85, 205) if self._is_light else QColor(218, 224, 236, 152)
        painter.setPen(brand_col)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, label)

        # 在线状态微点（翡翠绿 + 极淡光晕）
        dot_cx = text_x - 8.5
        dot_cy = self.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        if self._is_light:
            painter.setBrush(QColor(16, 185, 129, 44))
            painter.drawEllipse(QPointF(dot_cx, dot_cy), 4.4, 4.4)
            painter.setBrush(QColor(16, 185, 129, 240))
            painter.drawEllipse(QPointF(dot_cx, dot_cy), 2.3, 2.3)
        else:
            painter.setBrush(QColor(52, 211, 153, 52))
            painter.drawEllipse(QPointF(dot_cx, dot_cy), 4.4, 4.4)
            painter.setBrush(QColor(52, 211, 153, 235))
            painter.drawEllipse(QPointF(dot_cx, dot_cy), 2.3, 2.3)


class FluentTrayMenu(QWidget):
    """Windows 11 Fluent Design 风格自定义系统托盘弹出菜单。"""

    open_popup_requested = pyqtSignal()
    open_settings_requested = pyqtSignal()
    region_capture_requested = pyqtSignal()
    open_refboard_requested = pyqtSignal()
    video_requested = pyqtSignal()
    open_screenshot_dir_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(
        self,
        *,
        smart_hotkey: str = "Alt+Q",
        region_hotkey: str = "Alt+Shift+Q",
        lang: str = "zh",
        is_light: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._lang = "en" if lang == "en" else "zh"
        self._is_light = bool(is_light)
        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._active_idx = -1
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(130)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        root = QVBoxLayout(self)
        root.setContentsMargins(
            SHADOW_PAD + CARD_PAD_X,
            SHADOW_PAD + CARD_PAD_Y,
            SHADOW_PAD + CARD_PAD_X,
            SHADOW_PAD + CARD_PAD_Y,
        )
        root.setSpacing(2)

        # 1. 紧凑顶栏（左上角齿轮设置按钮 + 右侧 QuickAsk 状态标识）
        self.header = _TrayHeaderBar(self, is_light=self._is_light)
        self.header.settings_clicked.connect(lambda: self._trigger_and_close(self.open_settings_requested))
        self._dividers: List[_HairlineDivider] = [
            _HairlineDivider(self, is_light=self._is_light),
            _HairlineDivider(self, is_light=self._is_light),
        ]
        root.addWidget(self.header)
        root.addWidget(self._dividers[0])

        # 2. 主菜单项
        self.item_open = _FluentMenuItem(
            icon_kind="window",
            title="打开悬浮提问窗",
            shortcut=smart_hotkey,
            is_light=self._is_light,
            parent=self,
        )
        self.item_capture = _FluentMenuItem(
            icon_kind="crop",
            title="框选截屏",
            shortcut=region_hotkey,
            is_light=self._is_light,
            parent=self,
        )
        self.item_refboard = _FluentMenuItem(
            icon_kind="board",
            title="参考图画板",
            shortcut="",
            is_light=self._is_light,
            parent=self,
        )
        self.item_video = _FluentMenuItem(
            icon_kind="video", title="视频贴屏", shortcut="", is_light=self._is_light, parent=self,
        )
        self.item_video.clicked.connect(lambda: self._trigger_and_close(self.video_requested))
        self.item_video.setVisible(os.name == "nt")
        self.item_dir = _FluentMenuItem(
            icon_kind="folder",
            title="打开截图目录",
            shortcut="",
            is_light=self._is_light,
            parent=self,
        )
        self.item_quit = _FluentMenuItem(
            icon_kind="power",
            title="退出 QuickAsk",
            shortcut="",
            danger=True,
            is_light=self._is_light,
            parent=self,
        )

        self._items: List[_FluentMenuItem] = [
            self.item_open,
            self.item_capture,
            self.item_refboard,
            *([self.item_video] if os.name == "nt" else []),
            self.item_dir,
            self.item_quit,
        ]

        self.item_open.clicked.connect(lambda: self._trigger_and_close(self.open_popup_requested))
        self.item_capture.clicked.connect(lambda: self._trigger_and_close(self.region_capture_requested))
        self.item_refboard.clicked.connect(lambda: self._trigger_and_close(self.open_refboard_requested))
        self.item_dir.clicked.connect(lambda: self._trigger_and_close(self.open_screenshot_dir_requested))
        self.item_quit.clicked.connect(lambda: self._trigger_and_close(self.quit_requested))

        for item in self._items:
            item.hovered.connect(self._on_item_hovered)

        root.addWidget(self.item_open)
        root.addWidget(self.item_capture)
        root.addWidget(self.item_refboard)
        root.addWidget(self.item_video)
        root.addWidget(self.item_dir)
        root.addWidget(self._dividers[1])
        root.addWidget(self.item_quit)

        self.setFixedWidth(CARD_WIDTH + SHADOW_PAD * 2)
        self.set_language(self._lang)
        self.set_theme(self._is_light)
        self.adjustSize()

    def set_theme(self, is_light: bool) -> None:
        """实时同步主窗深色/浅色主题。"""
        self._is_light = bool(is_light)
        self.header.set_theme(self._is_light)
        for div in self._dividers:
            div.set_theme(self._is_light)
        for item in self._items:
            item.set_theme(self._is_light)
        self.update()

    @property
    def card_size(self) -> QSize:
        return QSize(self.width() - SHADOW_PAD * 2, self.height() - SHADOW_PAD * 2)

    def set_language(self, lang: str) -> None:
        from i18n import t

        self._lang = "en" if lang == "en" else "zh"
        self.header.set_settings_tooltip(t("tray_settings", self._lang))
        self.item_open.set_title(t("tray_open_popup", self._lang))
        self.item_capture.set_title(t("tray_region_capture", self._lang))
        self.item_refboard.set_title(t("tray_open_refboard", self._lang))
        self.item_video.set_title("Pin Bilibili video" if self._lang == "en" else "B 站视频贴屏")
        self.item_dir.set_title(t("tray_open_dir", self._lang))
        self.item_quit.set_title(t("tray_quit", self._lang))

    def update_hotkeys(self, smart_hotkey: str, region_hotkey: str) -> None:
        self.item_open.set_shortcut(smart_hotkey)
        self.item_capture.set_shortcut(region_hotkey)

    def _trigger_and_close(self, sig) -> None:
        self.hide()
        sig.emit()

    def _on_item_hovered(self, hovered_item: _FluentMenuItem) -> None:
        self.header.btn_settings.set_hovered_visual(False)
        for idx, item in enumerate(self._items):
            if item is hovered_item:
                self._active_idx = idx
            else:
                if item._is_active:
                    item.set_active_visual(False)

    def _set_keyboard_index(self, idx: int) -> None:
        # 索引 0..len(items)-1 为菜单项，len(items) 为顶部设置齿轮按钮，支持完整键盘循环导航
        total = len(self._items) + 1
        if total <= 0:
            return
        self._active_idx = idx % total
        for i, item in enumerate(self._items):
            item.set_active_visual(i == self._active_idx)
        self.header.btn_settings.set_hovered_visual(self._active_idx == len(self._items))

    def _reset_hover_states(self) -> None:
        self._active_idx = -1
        self.header.btn_settings.set_hovered_visual(False, immediate=True)
        for item in self._items:
            item.set_active_visual(False, immediate=True)

    def popup_at(self, anchor: Optional[QPoint] = None) -> None:
        """在指定屏幕坐标附近弹出，自动避开任务栏与屏幕四边，并先绑定目标屏幕防异 DPI 偏移。"""
        pt = anchor if anchor is not None else QCursor.pos()
        screen = QGuiApplication.screenAt(pt) or QGuiApplication.primaryScreen()
        if screen is not None:
            # 提前确保原生句柄存在并绑定到目标屏幕，防止异 DPI 副屏任务栏定位错位
            self.winId()
            wh = self.windowHandle()
            if wh is not None and wh.screen() is not screen:
                wh.setScreen(screen)
        self.adjustSize()
        csize = self.card_size

        if screen is not None:
            avail = screen.availableGeometry()
            avail_tuple = (avail.left(), avail.top(), avail.width(), avail.height())
        else:
            avail_tuple = (0, 0, 1920, 1040)

        wx, wy = compute_tray_menu_position(
            (pt.x(), pt.y()),
            (csize.width(), csize.height()),
            avail_tuple,
            shadow_pad=SHADOW_PAD,
        )
        self._reset_hover_states()
        self.move(wx, wy)

        self._fade_anim.stop()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

        self._fade_anim.setStartValue(0.0)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        if key == Qt.Key.Key_Down:
            next_idx = 0 if self._active_idx < 0 else self._active_idx + 1
            self._set_keyboard_index(next_idx)
            event.accept()
            return
        if key == Qt.Key.Key_Up:
            prev_idx = len(self._items) if self._active_idx < 0 else self._active_idx - 1
            self._set_keyboard_index(prev_idx)
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if 0 <= self._active_idx < len(self._items):
                self._items[self._active_idx].clicked.emit()
                event.accept()
                return
            if self._active_idx == len(self._items):
                self.header.btn_settings.clicked.emit()
                event.accept()
                return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        card_rect = QRectF(
            SHADOW_PAD,
            SHADOW_PAD,
            self.width() - SHADOW_PAD * 2,
            self.height() - SHADOW_PAD * 2,
        )

        # 1. 多层柔和扩散阴影（底部略偏移，深浅双主题独立阴影透明度，浅色轻盈不发脏）
        if self._is_light:
            shadow_layers = (
                (10.0, 4.0, 5),
                (7.0, 3.0, 9),
                (4.5, 2.0, 14),
                (2.2, 1.0, 20),
            )
            shadow_rgb = (15, 23, 42)
        else:
            shadow_layers = (
                (10.0, 4.0, 8),
                (7.0, 3.0, 14),
                (4.5, 2.0, 22),
                (2.2, 1.0, 34),
            )
            shadow_rgb = (4, 6, 12)
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, y_off, alpha in shadow_layers:
            s_rect = card_rect.adjusted(-spread, -spread + y_off, spread, spread + y_off)
            painter.setBrush(QColor(shadow_rgb[0], shadow_rgb[1], shadow_rgb[2], alpha))
            painter.drawPath(smooth_rect(s_rect, CARD_RADIUS + spread))

        # 2. 主体半透明圆角卡片 + 柔和顶部光泽层次
        if self._is_light:
            painter.setBrush(QColor(252, 253, 255, 244))
            painter.drawPath(smooth_rect(card_rect, CARD_RADIUS))

            sheen = QLinearGradient(card_rect.topLeft(), card_rect.bottomLeft())
            sheen.setColorAt(0.0, QColor(255, 255, 255, 90))
            sheen.setColorAt(0.32, QColor(255, 255, 255, 22))
            sheen.setColorAt(1.0, QColor(226, 232, 240, 28))
            painter.setBrush(QBrush(sheen))
            painter.drawPath(smooth_rect(card_rect, CARD_RADIUS))

            border_col = QColor(15, 23, 42, 26)
        else:
            painter.setBrush(QColor(30, 32, 37, 242))
            painter.drawPath(smooth_rect(card_rect, CARD_RADIUS))

            sheen = QLinearGradient(card_rect.topLeft(), card_rect.bottomLeft())
            sheen.setColorAt(0.0, QColor(255, 255, 255, 11))
            sheen.setColorAt(0.28, QColor(255, 255, 255, 3))
            sheen.setColorAt(1.0, QColor(0, 0, 0, 14))
            painter.setBrush(QBrush(sheen))
            painter.drawPath(smooth_rect(card_rect, CARD_RADIUS))

            border_col = QColor(255, 255, 255, 22)

        # 3. 1px 细腻发丝边框
        border_rect = card_rect.adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(border_col, 1.0))
        painter.drawPath(smooth_rect(border_rect, CARD_RADIUS - 0.5))
