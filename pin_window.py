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

from PyQt5.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QGuiApplication,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PyQt5.QtWidgets import QApplication, QFileDialog, QWidget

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


def clamp_pin_scale(scale: float) -> float:
    return max(MIN_SCALE, min(MAX_SCALE, float(scale)))


def clamp_pin_opacity(opacity: float) -> float:
    return max(MIN_OPACITY, min(MAX_OPACITY, float(opacity)))


def draw_compact_icon(painter: QPainter, kind: str, rect: QRectF, color: QColor) -> None:
    """绘制 13px 统一线性矢量图标（圆角端点、抗锯齿、高 DPI 零发虚）。"""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(QPen(color, 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)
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
        painter.setPen(Qt.NoPen)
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
        self._row_rects: List[QRectF] = []
        self._seg_rects: List[List[QRectF]] = []

        self.setWindowFlags(
            Qt.Popup
            | Qt.FramelessWindowHint
            | Qt.NoDropShadowWindowHint
            | Qt.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(110)
        self._fade_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._rebuild_geometry()

    def action_labels(self) -> List[str]:
        return [r.label for r in self._rows if r.kind != "separator" and r.label]

    def _measure_compact_width(self) -> int:
        """按实际内容紧致测算卡片宽度，严格保持 左右留白 = 2 × 上下留白，杜绝中间大片空洞。"""
        if self._explicit_width is not None:
            return max(160, self._explicit_width)

        from PyQt5.QtGui import QFontMetrics

        text_font = QFont("Microsoft YaHei UI", 9)
        accent_font = QFont(text_font)
        accent_font.setWeight(QFont.DemiBold)
        mono_font = QFont("Consolas", 8)
        mono_font.setStyleHint(QFont.Monospace)

        fm_text = QFontMetrics(text_font)
        fm_accent = QFontMetrics(accent_font)
        fm_mono = QFontMetrics(mono_font)

        # 总水平外边距：左 = MENU_PAD_X + MENU_ROW_PAD_X (14px)，右 = 14px；上下总留白 = 7px (严格 2:1)
        side_total = (MENU_PAD_X + MENU_ROW_PAD_X) * 2
        icon_block = 13 + 7  # 13px 图标 + 7px 间距
        max_w = 168

        for row in self._rows:
            if row.kind == "separator":
                continue
            fm = fm_accent if row.accent else fm_text
            label_w = fm.horizontalAdvance(row.label)
            if row.kind == "segments":
                n = len(row.segments or ())
                pills_w = n * 24 + max(0, n - 1) * 2
                need = side_total + icon_block + label_w + 10 + pills_w
            elif row.kind == "toggle":
                need = side_total + icon_block + label_w + 14 + 14
            elif row.shortcut:
                sc_w = fm_mono.horizontalAdvance(row.shortcut)
                need = side_total + icon_block + label_w + 14 + sc_w
            else:
                need = side_total + icon_block + label_w + 6
            if need > max_w:
                max_w = need
        return int(max_w)

    def _rebuild_geometry(self) -> None:
        self._card_w = self._measure_compact_width()
        self._row_rects = []
        self._seg_rects = []
        y = float(MENU_SHADOW_PAD + MENU_PAD_Y)
        left = float(MENU_SHADOW_PAD + MENU_PAD_X)
        inner_w = float(self._card_w - MENU_PAD_X * 2)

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
                n = len(row.segments)
                pw = 24.0
                pill_gap = 2.0
                pills_w = n * pw + max(0, n - 1) * pill_gap
                px = rect.right() - MENU_ROW_PAD_X - pills_w
                py = rect.top() + 3.0
                ph = rect.height() - 6.0
                for _ in range(n):
                    segs.append(QRectF(px, py, pw, ph))
                    px += pw + pill_gap
            self._seg_rects.append(segs)
            y += h

        card_h = int(round(y - MENU_SHADOW_PAD + MENU_PAD_Y))
        self.setFixedSize(self._card_w + MENU_SHADOW_PAD * 2, card_h + MENU_SHADOW_PAD * 2)

    def popup_at(self, global_pos: QPoint) -> None:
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
        r_idx, s_idx = self._hit_test(event.pos())
        if r_idx != self._hover_row or s_idx != self._hover_seg:
            self._hover_row = r_idx
            self._hover_seg = s_idx
            self.update()
        if r_idx >= 0 and (self._rows[r_idx].kind != "segments" or s_idx >= 0):
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.setCursor(Qt.ArrowCursor)

    def leaveEvent(self, event) -> None:
        self._hover_row = -1
        self._hover_seg = -1
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.LeftButton:
            return
        r_idx, s_idx = self._hit_test(event.pos())
        if r_idx < 0:
            self.close()
            return
        row = self._rows[r_idx]
        if row.kind == "segments":
            if row.segments and 0 <= s_idx < len(row.segments):
                _, _, cb = row.segments[s_idx]
                self.close()
                cb()
            return
        cb = row.callback
        self.close()
        if cb is not None:
            cb()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key_Escape:
            self.close()
            return
        navigable = [i for i, r in enumerate(self._rows) if r.kind in ("action", "toggle")]
        if not navigable:
            return
        if key == Qt.Key_Down:
            if self._hover_row not in navigable:
                self._hover_row = navigable[0]
            else:
                self._hover_row = navigable[(navigable.index(self._hover_row) + 1) % len(navigable)]
            self.update()
            return
        if key == Qt.Key_Up:
            if self._hover_row not in navigable:
                self._hover_row = navigable[-1]
            else:
                self._hover_row = navigable[(navigable.index(self._hover_row) - 1) % len(navigable)]
            self.update()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if 0 <= self._hover_row < len(self._rows):
                cb = self._rows[self._hover_row].callback
                self.close()
                if cb is not None:
                    cb()
                return
        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        card = QRectF(
            MENU_SHADOW_PAD,
            MENU_SHADOW_PAD,
            self.width() - MENU_SHADOW_PAD * 2,
            self.height() - MENU_SHADOW_PAD * 2,
        )
        radius = 10.0

        # 偏移多层柔影
        p.setPen(Qt.NoPen)
        for spread, y_off, alpha in ((8.0, 4.0, 12), (5.0, 2.5, 20), (2.0, 1.0, 32)):
            p.setBrush(QColor(4, 6, 12, alpha))
            p.drawRoundedRect(
                card.adjusted(-spread, -spread + y_off, spread, spread + y_off),
                radius + spread * 0.35,
                radius + spread * 0.35,
            )

        if self._is_light:
            bg_col = QColor(255, 255, 255, 248)
            border_col = QColor(15, 23, 42, 28)
            sep_col = QColor(15, 23, 42, 18)
            fg_main = QColor("#14171F")
            fg_muted = QColor("#64748B")
            hover_bg = QColor(15, 23, 42, 16)
            danger_bg = QColor(239, 68, 68, 22)
            danger_fg = QColor("#DC2626")
            seg_bg = QColor(15, 23, 42, 12)
            seg_active_bg = QColor("#14171F")
            seg_active_fg = QColor("#FFFFFF")
        else:
            bg_col = QColor(21, 23, 29, 248)
            border_col = QColor(255, 255, 255, 26)
            sep_col = QColor(255, 255, 255, 18)
            fg_main = QColor("#E8ECF4")
            fg_muted = QColor("#7B8498")
            hover_bg = QColor(255, 255, 255, 19)
            danger_bg = QColor(244, 63, 94, 34)
            danger_fg = QColor("#FDA4AF")
            seg_bg = QColor(255, 255, 255, 14)
            seg_active_bg = QColor("#F1F5F9")
            seg_active_fg = QColor("#0F1117")

        p.setBrush(bg_col)
        p.drawRoundedRect(card, radius, radius)
        if not self._is_light:
            sheen = QLinearGradient(card.topLeft(), card.bottomLeft())
            sheen.setColorAt(0.0, QColor(255, 255, 255, 10))
            sheen.setColorAt(0.3, QColor(255, 255, 255, 2))
            sheen.setColorAt(1.0, QColor(0, 0, 0, 12))
            p.setBrush(QBrush(sheen))
            p.drawRoundedRect(card, radius, radius)

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(border_col, 1.0))
        p.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)

        text_font = QFont("Microsoft YaHei UI", 9)
        text_font.setWeight(QFont.Normal)
        accent_font = QFont(text_font)
        accent_font.setWeight(QFont.DemiBold)
        mono_font = QFont("Consolas", 8)
        mono_font.setStyleHint(QFont.Monospace)

        for idx, (row, rect) in enumerate(zip(self._rows, self._row_rects)):
            if row.kind == "separator":
                sy = rect.center().y()
                p.setPen(QPen(sep_col, 1.0))
                p.drawLine(QPointF(rect.left() + MENU_ROW_PAD_X, sy), QPointF(rect.right() - MENU_ROW_PAD_X, sy))
                continue

            is_hover = idx == self._hover_row

            if row.kind == "segments":
                icon_r = QRectF(rect.left() + MENU_ROW_PAD_X, rect.center().y() - 6.5, 13.0, 13.0)
                draw_compact_icon(p, row.icon or "opacity", icon_r, fg_muted)
                p.setFont(text_font)
                p.setPen(fg_muted)
                p.drawText(QRectF(icon_r.right() + 7.0, rect.top(), 46.0, rect.height()), Qt.AlignVCenter | Qt.AlignLeft, row.label)

                if row.segments:
                    p.setFont(mono_font)
                    for sidx, ((seg_lbl, active, _cb), srect) in enumerate(zip(row.segments, self._seg_rects[idx])):
                        seg_hover = is_hover and sidx == self._hover_seg
                        p.setPen(Qt.NoPen)
                        if active:
                            p.setBrush(seg_active_bg)
                            p.drawRoundedRect(srect, 4.5, 4.5)
                            p.setPen(seg_active_fg)
                        else:
                            p.setBrush(hover_bg if seg_hover else seg_bg)
                            p.drawRoundedRect(srect, 4.5, 4.5)
                            p.setPen(fg_main if seg_hover else fg_muted)
                        p.drawText(srect, Qt.AlignCenter, seg_lbl)
                continue

            if is_hover:
                p.setPen(Qt.NoPen)
                p.setBrush(danger_bg if row.danger else hover_bg)
                p.drawRoundedRect(rect, 5.5, 5.5)

            if row.danger:
                fg = danger_fg if is_hover else (QColor("#E11D48") if self._is_light else QColor("#D48996"))
                icon_col = fg
            elif row.accent:
                fg = QColor("#0F1117") if self._is_light else QColor("#FFFFFF")
                icon_col = QColor("#2563EB") if self._is_light else QColor("#F8FAFC")
            else:
                fg = fg_main
                icon_col = fg_main if is_hover else fg_muted

            icon_r = QRectF(rect.left() + MENU_ROW_PAD_X, rect.center().y() - 6.5, 13.0, 13.0)
            if row.kind == "toggle":
                if row.checked:
                    # 主界面同款激活小底框（微亮底 + 1px 发丝边 + 亮白图钉）
                    badge = QRectF(icon_r.center().x() - 9.5, icon_r.center().y() - 9.5, 19.0, 19.0)
                    badge_bg = QColor(15, 23, 42, 20) if self._is_light else QColor(255, 255, 255, 28)
                    badge_bd = QColor(15, 23, 42, 42) if self._is_light else QColor(255, 255, 255, 52)
                    p.setBrush(badge_bg)
                    p.setPen(QPen(badge_bd, 0.9))
                    p.drawRoundedRect(badge, 5.0, 5.0)
                    toggle_icon_col = QColor("#0F1117") if self._is_light else QColor("#FFFFFF")
                else:
                    toggle_icon_col = fg_main if is_hover else fg_muted
                if row.icon:
                    draw_compact_icon(p, row.icon, icon_r, toggle_icon_col)
            elif row.icon:
                draw_compact_icon(p, row.icon, icon_r, icon_col)

            right_reserve = 22.0 if row.kind == "toggle" else (42.0 if row.shortcut else MENU_ROW_PAD_X)
            label_r = QRectF(icon_r.right() + 8.0, rect.top(), rect.width() - (icon_r.right() - rect.left()) - right_reserve - 6.0, rect.height())
            p.setFont(accent_font if row.accent else text_font)
            p.setPen(fg)
            p.drawText(label_r, Qt.AlignVCenter | Qt.AlignLeft, row.label)

            if row.kind == "toggle":
                # 仅在开启时于右侧留一枚 11px 极细抗锯齿小对勾，零视觉压迫感
                if row.checked:
                    chk_col = QColor("#14171F") if self._is_light else QColor(236, 240, 248, 210)
                    chk_r = QRectF(rect.right() - MENU_ROW_PAD_X - 11.0, rect.center().y() - 5.5, 11.0, 11.0)
                    draw_compact_icon(p, "check", chk_r, chk_col)
            elif row.shortcut:
                p.setFont(mono_font)
                p.setPen(fg_muted)
                sc_r = QRectF(rect.right() - 48.0 - MENU_ROW_PAD_X, rect.top(), 48.0, rect.height())
                p.drawText(sc_r, Qt.AlignVCenter | Qt.AlignRight, row.shortcut)


class PinnedImageWindow(QWidget):
    """单张图片悬浮贴屏窗口。"""

    ask_ai_requested = pyqtSignal(str)
    send_to_board_requested = pyqtSignal(str)
    closed = pyqtSignal(object)

    def __init__(
        self,
        pixmap: QPixmap,
        *,
        image_path: Optional[Path] = None,
        anchor: Optional[QPoint] = None,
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

        self._hovered = False
        self._hover_btn = ""
        self._dragging = False
        self._drag_start_global = QPoint()
        self._drag_start_win = QPoint()
        self._hud_text = ""
        self._hud_timer = QTimer(self)
        self._hud_timer.setSingleShot(True)
        self._hud_timer.timeout.connect(self._clear_hud)
        self._active_menu: Optional[CompactContextMenu] = None

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        screen = QGuiApplication.screenAt(anchor) if anchor is not None else None
        screen = screen or QGuiApplication.primaryScreen()
        dpr = float(self._source_pixmap.devicePixelRatio() or 1.0)
        self._base_w = max(48.0, self._source_pixmap.width() / dpr)
        self._base_h = max(48.0, self._source_pixmap.height() / dpr)

        if screen is not None:
            avail = screen.availableGeometry()
            max_w = max(240.0, avail.width() * 0.65)
            max_h = max(180.0, avail.height() * 0.65)
            fit = min(1.0, max_w / self._base_w, max_h / self._base_h)
            self._scale = clamp_pin_scale(fit)
        else:
            self._scale = 1.0

        self._apply_window_size(keep_center=False)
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

    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "zh"

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self.update()

    def _image_rect(self) -> QRectF:
        return QRectF(
            SHADOW_PAD,
            SHADOW_PAD,
            max(24.0, self.width() - SHADOW_PAD * 2),
            max(24.0, self.height() - SHADOW_PAD * 2),
        )

    def _overlay_capsule_and_buttons(self) -> Tuple[QRectF, List[Tuple[str, QRectF]]]:
        """右上角单一整合式紧凑微胶囊浮岛（问 AI / 收入画板 / 主界面同款置顶 / 关闭，左右留白 = 2 × 上下留白）。"""
        img = self._image_rect()
        if img.width() < 136 or img.height() < 52:
            return QRectF(), []
        btn_w, btn_h = 24.0, 20.0
        pad_x, pad_y = 4.0, 2.0
        gap = 2.0
        kinds = ("ask", "board", "pin", "close")
        total_w = pad_x * 2 + btn_w * len(kinds) + gap * (len(kinds) - 1)
        total_h = pad_y * 2 + btn_h
        capsule = QRectF(img.right() - total_w - 8.0, img.top() + 6.0, total_w, total_h)
        bx = capsule.left() + pad_x
        by = capsule.top() + pad_y
        btns = [
            (k, QRectF(bx + idx * (btn_w + gap), by, btn_w, btn_h))
            for idx, k in enumerate(kinds)
        ]
        return capsule, btns

    def _hit_overlay_button(self, pos: QPoint) -> str:
        if not self._hovered:
            return ""
        pt = QPointF(pos)
        _, btns = self._overlay_capsule_and_buttons()
        for kind, rect in btns:
            if rect.contains(pt):
                return kind
        return ""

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

    def _apply_window_size(self, *, keep_center: bool = True) -> None:
        old_center = self.frameGeometry().center() if keep_center else None
        img_w = max(48, int(round(self._base_w * self._scale)))
        img_h = max(48, int(round(self._base_h * self._scale)))
        new_w = img_w + SHADOW_PAD * 2
        new_h = img_h + SHADOW_PAD * 2
        self.resize(new_w, new_h)
        if old_center is not None:
            self.move(old_center.x() - new_w // 2, old_center.y() - new_h // 2)
        self.update()

    def set_scale(self, scale: float, *, show_hud: bool = True) -> None:
        new_scale = clamp_pin_scale(scale)
        if abs(new_scale - self._scale) < 1e-4:
            return
        if abs(self._scale - 1.0) > 0.02 and abs(new_scale - 1.0) <= 0.02:
            self._last_non_one_scale = self._scale
        self._scale = new_scale
        self._apply_window_size(keep_center=True)
        if show_hud:
            self._show_hud(f"{int(round(self._scale * 100))}%")

    def set_pin_opacity(self, opacity: float, *, show_hud: bool = True) -> None:
        new_opacity = clamp_pin_opacity(opacity)
        self._opacity = new_opacity
        self.setWindowOpacity(new_opacity)
        if show_hud:
            from i18n import t

            self._show_hud(f"{t('pin_opacity', self._lang)} {int(round(new_opacity * 100))}%")

    def set_always_on_top(self, enabled: bool, *, show_hud: bool = False) -> None:
        self._always_on_top = bool(enabled)
        was_visible = self.isVisible()
        flags = Qt.FramelessWindowHint | Qt.Tool
        if self._always_on_top:
            flags |= Qt.WindowStaysOnTopHint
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

    def copy_to_clipboard(self) -> None:
        from i18n import t

        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setPixmap(self._source_pixmap)
            self._show_hud(t("pin_copied", self._lang))

    def trigger_ask_ai(self) -> None:
        path = self.ensure_saved_path()
        if path is not None:
            self.ask_ai_requested.emit(str(path))

    def trigger_send_to_board(self) -> None:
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

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        img = self._image_rect()
        radius = 4.0

        # 1. 柔和偏移投影
        painter.setPen(Qt.NoPen)
        for spread, y_off, alpha in ((6.0, 3.0, 14), (3.2, 1.6, 24), (1.4, 0.8, 36)):
            painter.setBrush(QColor(4, 6, 12, alpha))
            painter.drawRoundedRect(
                img.adjusted(-spread, -spread + y_off, spread, spread + y_off),
                radius + spread * 0.35,
                radius + spread * 0.35,
            )

        # 2. 原图轻微圆角绘制
        clip_path = QPainterPath()
        clip_path.addRoundedRect(img, radius, radius)
        painter.save()
        painter.setClipPath(clip_path)
        painter.drawPixmap(img.toRect(), self._source_pixmap)
        painter.restore()

        # 3. 1px 极简发丝收边（悬停呈现克制冷白高光，无老式粗蓝框）
        border_color = QColor(248, 250, 252, 160) if self._hovered else QColor(255, 255, 255, 48)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border_color, 1.0))
        painter.drawRoundedRect(img.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        # 4. 悬停时右上角浮现单一紧凑微胶囊浮岛
        if self._hovered:
            capsule, btns = self._overlay_capsule_and_buttons()
            if not capsule.isNull():
                painter.setPen(QPen(QColor(255, 255, 255, 32), 0.9))
                painter.setBrush(QColor(18, 20, 26, 228))
                painter.drawRoundedRect(capsule, 7.0, 7.0)

                for kind, rect in btns:
                    active = kind == self._hover_btn
                    painter.setPen(Qt.NoPen)
                    if kind == "ask":
                        bg = QColor("#FFFFFF") if active else QColor("#F1F5F9")
                        fg = QColor("#0F1117")
                        painter.setBrush(bg)
                        painter.drawRoundedRect(rect, 5.0, 5.0)
                    elif kind == "pin":
                        # 主界面同款置顶激活态（微亮玻璃底 + 1px 细边 + 亮白图钉）
                        if self._always_on_top:
                            painter.setBrush(QColor(255, 255, 255, 44 if active else 30))
                            painter.setPen(QPen(QColor(255, 255, 255, 62), 0.85))
                            painter.drawRoundedRect(rect.adjusted(0.4, 0.4, -0.4, -0.4), 5.0, 5.0)
                            fg = QColor("#FFFFFF")
                        else:
                            if active:
                                painter.setBrush(QColor(255, 255, 255, 26))
                                painter.drawRoundedRect(rect, 5.0, 5.0)
                            fg = QColor("#E2E8F0") if active else QColor("#8B93A6")
                    elif kind == "close":
                        if active:
                            painter.setBrush(QColor(244, 63, 94, 190))
                            painter.drawRoundedRect(rect, 5.0, 5.0)
                        fg = QColor("#FFFFFF") if active else QColor("#A1A8B8")
                    else:
                        if active:
                            painter.setBrush(QColor(255, 255, 255, 32))
                            painter.drawRoundedRect(rect, 5.0, 5.0)
                        fg = QColor("#FFFFFF") if active else QColor("#CBD5E1")
                    icon_box = QRectF(rect.center().x() - 6.0, rect.center().y() - 6.0, 12.0, 12.0)
                    draw_compact_icon(painter, kind, icon_box, fg)

        # 5. 左下角紧凑等宽状态微胶囊（左右留白 = 2 × 上下留白）
        if self._hud_text:
            font = QFont("Consolas", 8)
            font.setStyleHint(QFont.Monospace)
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(self._hud_text) + 16
            th = fm.height() + 8
            pill = QRectF(img.left() + 8.0, img.bottom() - th - 6.0, tw, th)
            if pill.right() < img.right() - 6.0 and pill.top() > img.top() + 6.0:
                painter.setPen(QPen(QColor(255, 255, 255, 28), 0.9))
                painter.setBrush(QColor(16, 18, 24, 220))
                painter.drawRoundedRect(pill, 5.0, 5.0)
                painter.setPen(QColor("#E2E8F0"))
                painter.drawText(pill, Qt.AlignCenter, self._hud_text)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._hover_btn = ""
        self.setCursor(Qt.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            hit = self._hit_overlay_button(event.pos())
            if hit == "ask":
                self.trigger_ask_ai()
                return
            if hit == "board":
                self.trigger_send_to_board()
                return
            if hit == "pin":
                self.set_always_on_top(not self._always_on_top, show_hud=True)
                return
            if hit == "close":
                self.close()
                return
            self._dragging = True
            self._drag_start_global = event.globalPos()
            self._drag_start_win = self.pos()
            self.setCursor(Qt.ClosedHandCursor)
            self.raise_()
            event.accept()
            return
        if event.button() == Qt.MiddleButton:
            self.close()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            delta = event.globalPos() - self._drag_start_global
            self.move(self._drag_start_win + delta)
            event.accept()
            return
        hit = self._hit_overlay_button(event.pos())
        if hit != self._hover_btn:
            self._hover_btn = hit
            self.update()
        if hit:
            self.setCursor(Qt.PointingHandCursor)
            from i18n import t

            tips = {
                "ask": t("pin_ask_ai", self._lang),
                "board": t("pin_send_board", self._lang),
                "pin": t("pin_always_on_top", self._lang),
                "close": t("pin_close", self._lang),
            }
            self.setToolTip(tips.get(hit, ""))
        else:
            self.setCursor(Qt.OpenHandCursor)
            self.setToolTip("")
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self.setCursor(Qt.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton and not self._hit_overlay_button(event.pos()):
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
        step = 1 if delta > 0 else -1
        if event.modifiers() & Qt.ControlModifier:
            self.set_pin_opacity(self._opacity + step * 0.08)
        else:
            factor = 1.10 if step > 0 else (1.0 / 1.10)
            self.set_scale(self._scale * factor)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key_Escape:
            self.close()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.trigger_ask_ai()
            return
        if key == Qt.Key_1:
            self.set_scale(1.0)
            return
        if key == Qt.Key_P:
            self.set_always_on_top(not self._always_on_top, show_hud=True)
            return
        if key == Qt.Key_C and (event.modifiers() & Qt.ControlModifier):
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
            MenuRowSpec(
                "toggle",
                t("pin_always_on_top", self._lang),
                icon="pin",
                checked=self._always_on_top,
                callback=lambda: self.set_always_on_top(not self._always_on_top),
            ),
            MenuRowSpec("action", t("pin_reset_size", self._lang), icon="reset", shortcut="1", callback=lambda: self.set_scale(1.0)),
            MenuRowSpec("segments", t("pin_opacity", self._lang), icon="opacity", segments=opacity_segments),
            MenuRowSpec("separator"),
            MenuRowSpec("action", t("pin_close", self._lang), icon="close", shortcut="Esc", danger=True, callback=self.close),
        ]
        return CompactContextMenu(rows, is_light=self._is_light)

    def contextMenuEvent(self, event) -> None:
        self._active_menu = self.build_context_menu()
        self._active_menu.popup_at(event.globalPos())

    def closeEvent(self, event) -> None:
        self._hud_timer.stop()
        if self._active_menu is not None:
            try:
                self._active_menu.close()
            except Exception:
                pass
            self._active_menu = None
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
        show: bool = True,
    ) -> Optional[PinnedImageWindow]:
        path = Path(image_path)
        pix = QPixmap(str(path))
        if pix.isNull():
            return None
        return self.create_pin_from_pixmap(pix, image_path=path, anchor=anchor, show=show)

    def create_pin_from_pixmap(
        self,
        pixmap: QPixmap,
        *,
        image_path: Optional[Path] = None,
        anchor: Optional[QPoint] = None,
        show: bool = True,
    ) -> Optional[PinnedImageWindow]:
        if pixmap.isNull():
            return None
        win = PinnedImageWindow(
            pixmap,
            image_path=image_path,
            anchor=anchor,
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
