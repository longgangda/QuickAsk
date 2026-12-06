# -*- coding: utf-8 -*-
"""QuickAsk PureRef 风格无限参考图画板窗口（RefBoardWindow）。

特点：
- 纯 PyQt5 原生 QGraphicsView + QGraphicsScene 无限画布，零额外第三方依赖；
- 延续 QuickAsk 高定极简视觉（深浅双色、2:1 留白比例、主界面同款置顶图钉、CompactContextMenu 自绘右键菜单）；
- 非阻塞顶栏拖拽与四边/角落缩放（绝不使用 WM_NCLBUTTONDOWN / HTCAPTION）；
- 完整参考图交互：拖入/粘贴/截图导入、中键/空格/右键拖动平移、光标中心缩放、多选框选、
  四角等比缩放手柄、顶部旋转手柄（Shift 15° 吸附）、镜像/层级/一键网格排版、适应窗口；
- 自包含 .qref 工程文件打开/保存 + 防抖自动记忆恢复 + 选中图片一键发给 QuickAsk AI 提问或弹出单图贴屏。
"""

from __future__ import annotations

import math
from pathlib import Path
import tempfile
from typing import Dict, List, Optional, Sequence, Tuple

from PyQt5.QtCore import QBuffer, QIODevice, QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTransform,
    QWheelEvent,
)
from PyQt5.QtWidgets import (
    QApplication,
    QFileDialog,
    QGraphicsObject,
    QGraphicsScene,
    QGraphicsView,
    QStyleOptionGraphicsItem,
    QVBoxLayout,
    QWidget,
)

from pin_window import CompactContextMenu, MenuRowSpec, clamp_pin_opacity, draw_compact_icon
from refboard_store import (
    QREF_EXTENSION,
    RefBoardDocument,
    RefImageItem,
    SUPPORTED_IMAGE_SUFFIXES,
    compute_pack_grid_layout,
    detect_image_extension,
    load_qref,
    new_item_id,
    resolve_autosave_path,
    save_qref,
)

HEADER_HEIGHT = 34
RESIZE_EDGE = 6
MIN_BOARD_W = 420
MIN_BOARD_H = 300
MIN_ZOOM = 0.05
MAX_ZOOM = 16.0


def _pixmap_to_png_bytes(pixmap: QPixmap) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    pixmap.save(buf, "PNG")
    return bytes(buf.data())


def _draw_board_header_icon(painter: QPainter, kind: str, rect: QRectF, color: QColor) -> None:
    """绘制顶栏专属线性图标（复用 draw_compact_icon 并补齐 crop / fit）。"""
    if kind not in ("crop", "fit"):
        draw_compact_icon(painter, kind, rect, color)
        return
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(QPen(color, 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)
    s = min(rect.width(), rect.height()) / 13.0

    def p(x: float, y: float) -> QPointF:
        return QPointF(rect.left() + x * s, rect.top() + y * s)

    if kind == "crop":
        arm = 2.8
        for cx, cy, dx, dy in (
            (1.8, 1.8, arm, arm),
            (11.2, 1.8, -arm, arm),
            (1.8, 11.2, arm, -arm),
            (11.2, 11.2, -arm, -arm),
        ):
            painter.drawLine(p(cx, cy), p(cx + dx, cy))
            painter.drawLine(p(cx, cy), p(cx, cy + dy))
        painter.drawLine(p(6.5, 4.6), p(6.5, 8.4))
        painter.drawLine(p(4.6, 6.5), p(8.4, 6.5))
    elif kind == "fit":
        arm = 2.6
        for cx, cy, dx, dy in (
            (2.0, 2.0, arm, arm),
            (11.0, 2.0, -arm, arm),
            (2.0, 11.0, arm, -arm),
            (11.0, 11.0, -arm, -arm),
        ):
            painter.drawLine(p(cx, cy), p(cx + dx, cy))
            painter.drawLine(p(cx, cy), p(cx, cy + dy))
        painter.drawRoundedRect(QRectF(rect.left() + 4.4 * s, rect.top() + 4.4 * s, 4.2 * s, 4.2 * s), 0.8 * s, 0.8 * s)
    painter.restore()


class RefPixmapItem(QGraphicsObject):
    """参考图画板中的单个高清图片图元，自带屏幕自适应纤细选中框、四角缩放手柄与顶部旋转手柄。"""

    changed = pyqtSignal()

    def __init__(
        self,
        item_id: str,
        asset_name: str,
        pixmap: QPixmap,
        raw_bytes: bytes,
        *,
        scale: float = 1.0,
        rotation: float = 0.0,
        flip_x: bool = False,
        flip_y: bool = False,
    ) -> None:
        super().__init__()
        self.item_id = item_id
        self.asset_name = asset_name
        self.raw_bytes = raw_bytes
        self._pixmap = QPixmap(pixmap)
        self._w = float(max(1, self._pixmap.width()))
        self._h = float(max(1, self._pixmap.height()))
        self._scale = max(0.02, min(40.0, float(scale)))
        self._rot = float(rotation) % 360.0
        self._flip_x = bool(flip_x)
        self._flip_y = bool(flip_y)

        self._handle_mode: str = ""  # "", "scale_tl/tr/bl/br", "rotate"
        self._drag_start_scene = QPointF()
        self._drag_start_center_scene = QPointF()
        self._drag_start_scale = 1.0
        self._drag_start_dist = 1.0
        self._drag_start_angle = 0.0
        self._drag_start_rot = 0.0
        self._move_origin = QPointF()

        self.setFlags(
            QGraphicsObject.ItemIsSelectable
            | QGraphicsObject.ItemIsMovable
            | QGraphicsObject.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self._apply_transform()

    @property
    def natural_size(self) -> Tuple[int, int]:
        return int(self._w), int(self._h)

    @property
    def pixmap_copy(self) -> QPixmap:
        return QPixmap(self._pixmap)

    @property
    def scale_factor(self) -> float:
        return self._scale

    @property
    def rotation_deg(self) -> float:
        return self._rot

    @property
    def flip_x(self) -> bool:
        return self._flip_x

    @property
    def flip_y(self) -> bool:
        return self._flip_y

    def _view_scale(self) -> float:
        scene = self.scene()
        if scene is not None and scene.views():
            t = scene.views()[0].transform()
            return max(0.05, math.hypot(t.m11(), t.m12()))
        return 1.0

    def _apply_transform(self) -> None:
        cx, cy = self._w * 0.5, self._h * 0.5
        sx = self._scale * (-1.0 if self._flip_x else 1.0)
        sy = self._scale * (-1.0 if self._flip_y else 1.0)
        tr = QTransform()
        tr.translate(cx, cy)
        tr.rotate(self._rot)
        tr.scale(sx, sy)
        tr.translate(-cx, -cy)
        self.setTransform(tr)

    def set_item_scale(self, scale: float) -> None:
        self._scale = max(0.02, min(40.0, float(scale)))
        self._apply_transform()
        self.update()
        self.changed.emit()

    def set_item_rotation(self, degrees: float) -> None:
        self._rot = float(degrees) % 360.0
        self._apply_transform()
        self.update()
        self.changed.emit()

    def rotate_by(self, delta_deg: float) -> None:
        self.set_item_rotation(self._rot + delta_deg)

    def toggle_flip_x(self) -> None:
        self._flip_x = not self._flip_x
        self._apply_transform()
        self.update()
        self.changed.emit()

    def toggle_flip_y(self) -> None:
        self._flip_y = not self._flip_y
        self._apply_transform()
        self.update()
        self.changed.emit()

    def reset_transform_state(self) -> None:
        self._scale = 1.0
        self._rot = 0.0
        self._flip_x = False
        self._flip_y = False
        self._apply_transform()
        self.update()
        self.changed.emit()

    def to_model(self) -> RefImageItem:
        pos = self.pos()
        return RefImageItem(
            item_id=self.item_id,
            asset_name=self.asset_name,
            x=pos.x(),
            y=pos.y(),
            scale=self._scale,
            rotation=self._rot,
            flip_x=self._flip_x,
            flip_y=self._flip_y,
            z=self.zValue(),
            natural_width=int(self._w),
            natural_height=int(self._h),
        )

    def _inv_local_px(self) -> float:
        """将屏幕像素换算为图元局部坐标单位，保证缩放画布时手柄与边框视觉粗细恒定。"""
        return 1.0 / max(0.05, self._view_scale() * self._scale)

    def _handle_rects_local(self) -> Dict[str, QRectF]:
        u = self._inv_local_px()
        hs = 8.0 * u
        half = hs * 0.5
        rot_stem = 18.0 * u
        rot_r = 9.0 * u
        return {
            "scale_tl": QRectF(-half, -half, hs, hs),
            "scale_tr": QRectF(self._w - half, -half, hs, hs),
            "scale_bl": QRectF(-half, self._h - half, hs, hs),
            "scale_br": QRectF(self._w - half, self._h - half, hs, hs),
            "rotate": QRectF(self._w * 0.5 - rot_r * 0.5, -rot_stem - rot_r * 0.5, rot_r, rot_r),
        }

    def boundingRect(self) -> QRectF:
        u = self._inv_local_px()
        pad = 12.0 * u
        top_pad = 30.0 * u
        return QRectF(-pad, -top_pad, self._w + pad * 2, self._h + pad + top_pad)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(QRectF(0.0, 0.0, self._w, self._h))
        if self.isSelected():
            for rect in self._handle_rects_local().values():
                path.addRect(rect)
        return path

    def paint(self, painter: QPainter, _option: QStyleOptionGraphicsItem, _widget: Optional[QWidget] = None) -> None:
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        img_rect = QRectF(0.0, 0.0, self._w, self._h)
        painter.drawPixmap(img_rect, self._pixmap, QRectF(0.0, 0.0, self._w, self._h))

        u = self._inv_local_px()
        if not self.isSelected():
            # 未选中时仅保留极淡发丝边界，保证暗图在暗画布上依然分辨清晰
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 24), 1.0 * u))
            painter.drawRect(img_rect)
            return

        # 选中态：外暗影 + 1.4px 高亮冰白/亮蓝细框 + 四角紧凑方圆手柄 + 顶部旋转圆柄
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 125), 2.4 * u))
        painter.drawRect(img_rect)
        painter.setPen(QPen(QColor("#F8FAFC"), 1.35 * u))
        painter.drawRect(img_rect)

        handles = self._handle_rects_local()
        # 旋转细杆
        rot_center = handles["rotate"].center()
        painter.setPen(QPen(QColor(248, 250, 252, 200), 1.2 * u))
        painter.drawLine(QPointF(self._w * 0.5, 0.0), rot_center)

        painter.setPen(QPen(QColor("#0F1117"), 1.2 * u))
        painter.setBrush(QColor("#FFFFFF"))
        for name, rect in handles.items():
            if name == "rotate":
                painter.drawEllipse(rect)
            else:
                painter.drawRoundedRect(rect, 2.0 * u, 2.0 * u)

    def _hit_handle(self, local_pos: QPointF) -> str:
        if not self.isSelected():
            return ""
        u = self._inv_local_px()
        grow = 3.0 * u
        for name, rect in self._handle_rects_local().items():
            if rect.adjusted(-grow, -grow, grow, grow).contains(local_pos):
                return name
        return ""

    def hoverMoveEvent(self, event) -> None:
        hit = self._hit_handle(event.pos())
        if hit in ("scale_tl", "scale_br"):
            self.setCursor(Qt.SizeFDiagCursor)
        elif hit in ("scale_tr", "scale_bl"):
            self.setCursor(Qt.SizeBDiagCursor)
        elif hit == "rotate":
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.setCursor(Qt.OpenHandCursor)
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            hit = self._hit_handle(event.pos())
            if hit:
                self._handle_mode = hit
                self._drag_start_scene = event.scenePos()
                self._drag_start_center_scene = self.mapToScene(QPointF(self._w * 0.5, self._h * 0.5))
                self._drag_start_scale = self._scale
                dx = self._drag_start_scene.x() - self._drag_start_center_scene.x()
                dy = self._drag_start_scene.y() - self._drag_start_center_scene.y()
                self._drag_start_dist = max(8.0, math.hypot(dx, dy))
                self._drag_start_angle = math.degrees(math.atan2(dy, dx))
                self._drag_start_rot = self._rot
                event.accept()
                return
            self._move_origin = self.pos()
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._handle_mode:
            cur = event.scenePos()
            dx = cur.x() - self._drag_start_center_scene.x()
            dy = cur.y() - self._drag_start_center_scene.y()
            if self._handle_mode.startswith("scale_"):
                dist = max(4.0, math.hypot(dx, dy))
                ratio = dist / self._drag_start_dist
                self.prepareGeometryChange()
                self._scale = max(0.05, min(20.0, self._drag_start_scale * ratio))
                self._apply_transform()
                self.update()
            elif self._handle_mode == "rotate":
                angle = math.degrees(math.atan2(dy, dx))
                new_rot = (self._drag_start_rot + (angle - self._drag_start_angle)) % 360.0
                if event.modifiers() & Qt.ShiftModifier:
                    new_rot = round(new_rot / 15.0) * 15.0
                self.prepareGeometryChange()
                self._rot = new_rot % 360.0
                self._apply_transform()
                self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._handle_mode:
            self._handle_mode = ""
            self.changed.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton:
            self.setCursor(Qt.OpenHandCursor)
            if (self.pos() - self._move_origin).manhattanLength() > 0.5:
                self.changed.emit()


class RefBoardView(QGraphicsView):
    """无限画布视图：微点阵背景、中键/空格/右键平滑平移、光标中心缩放、拖放导入与右键上下文。"""

    files_dropped = pyqtSignal(list, QPointF)
    qref_dropped = pyqtSignal(str)
    zoom_changed = pyqtSignal(float)
    context_requested = pyqtSignal(QPoint, object)

    def __init__(self, scene: QGraphicsScene, *, is_light: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(scene, parent)
        self._is_light = bool(is_light)
        self._panning = False
        self._pan_btn = Qt.NoButton
        self._pan_start = QPoint()
        self._pan_moved = False
        self._space_held = False

        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.SmartViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setAcceptDrops(True)
        self.setStyleSheet("QGraphicsView { background: transparent; border: none; }")

    @property
    def zoom_factor(self) -> float:
        t = self.transform()
        return max(MIN_ZOOM, min(MAX_ZOOM, math.hypot(t.m11(), t.m12())))

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self.viewport().update()

    def set_zoom(self, zoom: float) -> None:
        z = max(MIN_ZOOM, min(MAX_ZOOM, float(zoom)))
        cur = self.zoom_factor
        if abs(z - cur) < 1e-4:
            return
        factor = z / cur
        self.scale(factor, factor)
        self.zoom_changed.emit(self.zoom_factor)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        bg = QColor("#F3F5F9") if self._is_light else QColor("#12141A")
        painter.fillRect(rect, bg)

        # 自适应疏密微点阵网格，避免缩小时噪点发灰
        z = self.zoom_factor
        step = 32.0
        while step * z < 18.0:
            step *= 2.0
        while step * z > 64.0:
            step *= 0.5

        left = math.floor(rect.left() / step) * step
        top = math.floor(rect.top() / step) * step
        dot_col = QColor(15, 23, 42, 26) if self._is_light else QColor(255, 255, 255, 22)
        painter.setPen(QPen(dot_col, max(1.0, 1.35 / max(0.3, z))))

        pts: List[QPointF] = []
        x = left
        # 上限保护，防止极端视图范围产生大量循环
        max_lines = 120
        cx_cnt = 0
        while x <= rect.right() and cx_cnt < max_lines:
            y = top
            cy_cnt = 0
            while y <= rect.bottom() and cy_cnt < max_lines:
                pts.append(QPointF(x, y))
                y += step
                cy_cnt += 1
            x += step
            cx_cnt += 1
        if pts:
            painter.drawPoints(*pts)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.12 if delta > 0 else (1.0 / 1.12)
        target = max(MIN_ZOOM, min(MAX_ZOOM, self.zoom_factor * factor))
        actual = target / self.zoom_factor
        if abs(actual - 1.0) > 1e-4:
            self.scale(actual, actual)
            self.zoom_changed.emit(self.zoom_factor)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self.viewport().setCursor(Qt.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            if not self._panning:
                self.viewport().setCursor(Qt.ArrowCursor)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MiddleButton or (event.button() == Qt.LeftButton and self._space_held):
            self._panning = True
            self._pan_btn = event.button()
            self._pan_start = event.pos()
            self._pan_moved = True
            self.viewport().setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.RightButton:
            # PureRef 经典手感：右键拖动平滑平移，原地右键点击弹紧凑菜单
            self._panning = True
            self._pan_btn = Qt.RightButton
            self._pan_start = event.pos()
            self._pan_moved = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            delta = event.pos() - self._pan_start
            if not self._pan_moved and delta.manhattanLength() > 4:
                self._pan_moved = True
                self.viewport().setCursor(Qt.ClosedHandCursor)
            if self._pan_moved:
                self._pan_start = event.pos()
                self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._panning and event.button() == self._pan_btn:
            was_right = self._pan_btn == Qt.RightButton
            moved = self._pan_moved
            self._panning = False
            self._pan_btn = Qt.NoButton
            self.viewport().setCursor(Qt.OpenHandCursor if self._space_held else Qt.ArrowCursor)
            if was_right and not moved:
                hit_item = self.itemAt(event.pos())
                self.context_requested.emit(event.globalPos(), hit_item)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        # 已在 mouseReleaseEvent 统一处理右键拖拽 vs 右键菜单
        event.accept()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        md = event.mimeData()
        if md is not None and (md.hasUrls() or md.hasImage()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        md = event.mimeData()
        if md is None:
            return
        scene_pos = self.mapToScene(event.pos())
        if md.hasUrls():
            img_paths: List[str] = []
            for url in md.urls():
                if not url.isLocalFile():
                    continue
                fp = Path(url.toLocalFile())
                if not fp.is_file():
                    continue
                suf = fp.suffix.lower()
                if suf == QREF_EXTENSION:
                    self.qref_dropped.emit(str(fp))
                    event.acceptProposedAction()
                    return
                if suf in SUPPORTED_IMAGE_SUFFIXES:
                    img_paths.append(str(fp))
            if img_paths:
                self.files_dropped.emit(img_paths, scene_pos)
                event.acceptProposedAction()
                return
        super().dropEvent(event)


class _BoardHeaderBar(QWidget):
    """34px 极简悬浮顶栏（2:1 留白、主界面同款激活图钉、纯矢量线性图标与非阻塞拖窗）。"""

    action_triggered = pyqtSignal(str)
    drag_delta = pyqtSignal(QPoint)

    def __init__(self, *, lang: str = "zh", is_light: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._lang = "en" if lang == "en" else "zh"
        self._is_light = bool(is_light)
        self._title = ""
        self._count = 0
        self._pinned = True
        self._hover_key = ""
        self._dragging = False
        self._drag_last_global = QPoint()
        self._btn_rects: List[Tuple[str, QRectF]] = []

        self.setFixedHeight(HEADER_HEIGHT)
        self.setMouseTracking(True)

    def set_state(
        self,
        *,
        title: Optional[str] = None,
        count: Optional[int] = None,
        pinned: Optional[bool] = None,
        lang: Optional[str] = None,
        is_light: Optional[bool] = None,
    ) -> None:
        if title is not None:
            self._title = title
        if count is not None:
            self._count = max(0, int(count))
        if pinned is not None:
            self._pinned = bool(pinned)
        if lang is not None:
            self._lang = "en" if lang == "en" else "zh"
        if is_light is not None:
            self._is_light = bool(is_light)
        self.update()

    def _compute_buttons(self) -> List[Tuple[str, QRectF]]:
        # 右侧动作键从左到右：导入 | 截屏 | 自动排版 | 适应窗口 | 分隔 | 保存 | 主界面同款置顶 | 关闭
        bw, bh = 26.0, 22.0
        gap = 3.0
        sep_w = 9.0
        right_margin = 10.0
        y = (self.height() - bh) * 0.5
        keys = ("import", "capture", "pack", "fit", "save", "pin", "close")
        rects: List[Tuple[str, QRectF]] = []
        x = float(self.width()) - right_margin
        for k in reversed(keys):
            x -= bw
            rects.append((k, QRectF(x, y, bw, bh)))
            if k == "save":
                x -= sep_w
            else:
                x -= gap
        rects.reverse()
        self._btn_rects = rects
        return rects

    def _hit_btn(self, pos: QPoint) -> str:
        pt = QPointF(pos)
        for k, r in self._btn_rects:
            if r.contains(pt):
                return k
        return ""

    def paintEvent(self, _event) -> None:
        from i18n import t

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        if self._is_light:
            bg = QColor(255, 255, 255, 236)
            line = QColor(15, 23, 42, 20)
            fg_main = QColor("#14171F")
            fg_muted = QColor("#64748B")
            pill_bg = QColor(15, 23, 42, 12)
            hover_bg = QColor(15, 23, 42, 16)
            pin_bg = QColor(15, 23, 42, 22)
            pin_bd = QColor(15, 23, 42, 42)
        else:
            bg = QColor(20, 22, 28, 240)
            line = QColor(255, 255, 255, 18)
            fg_main = QColor("#ECEFF5")
            fg_muted = QColor("#8B93A6")
            pill_bg = QColor(255, 255, 255, 14)
            hover_bg = QColor(255, 255, 255, 22)
            pin_bg = QColor(255, 255, 255, 30)
            pin_bd = QColor(255, 255, 255, 54)

        p.fillRect(self.rect(), bg)
        p.setPen(QPen(line, 1.0))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)

        # 左侧：画板图标 + 标题 + 2:1 紧致计数胶囊
        icon_r = QRectF(12.0, (self.height() - 13.0) * 0.5, 13.0, 13.0)
        draw_compact_icon(p, "board", icon_r, fg_main)

        title_text = self._title or t("board_title", self._lang)
        tf = QFont("Microsoft YaHei UI", 9)
        tf.setWeight(QFont.DemiBold)
        p.setFont(tf)
        fm_t = QFontMetrics(tf)
        tw = min(190, fm_t.horizontalAdvance(title_text))
        title_r = QRectF(icon_r.right() + 7.0, 0.0, tw + 4.0, float(self.height()))
        p.setPen(fg_main)
        p.drawText(title_r, Qt.AlignVCenter | Qt.AlignLeft, fm_t.elidedText(title_text, Qt.ElideRight, 190))

        badge_text = t("board_count_badge", self._lang, count=self._count)
        bf = QFont("Consolas", 8)
        bf.setStyleHint(QFont.Monospace)
        p.setFont(bf)
        fm_b = QFontMetrics(bf)
        bw = fm_b.horizontalAdvance(badge_text) + 12.0  # 左6 右6
        bh = fm_b.height() + 6.0  # 上3 下3 (严格 2:1)
        badge_r = QRectF(title_r.right() + 6.0, (self.height() - bh) * 0.5, bw, bh)
        p.setPen(Qt.NoPen)
        p.setBrush(pill_bg)
        p.drawRoundedRect(badge_r, 5.0, 5.0)
        p.setPen(fg_muted)
        p.drawText(badge_r, Qt.AlignCenter, badge_text)

        # 右侧紧凑按钮组
        btns = self._compute_buttons()
        icon_map = {
            "import": "open",
            "capture": "crop",
            "pack": "grid",
            "fit": "fit",
            "save": "save",
            "pin": "pin",
            "close": "close",
        }
        for key, rect in btns:
            if key == "save":
                sep_x = rect.left() - 5.0
                p.setPen(QPen(line, 1.0))
                p.drawLine(QPointF(sep_x, rect.top() + 4.0), QPointF(sep_x, rect.bottom() - 4.0))

            hovered = key == self._hover_key
            p.setPen(Qt.NoPen)
            if key == "pin" and self._pinned:
                p.setBrush(pin_bg)
                p.setPen(QPen(pin_bd, 0.9))
                p.drawRoundedRect(rect.adjusted(0.4, 0.4, -0.4, -0.4), 5.5, 5.5)
                ic = fg_main
            elif key == "close" and hovered:
                p.setBrush(QColor(244, 63, 94, 195))
                p.drawRoundedRect(rect, 5.5, 5.5)
                ic = QColor("#FFFFFF")
            else:
                if hovered:
                    p.setBrush(hover_bg)
                    p.drawRoundedRect(rect, 5.5, 5.5)
                ic = fg_main if hovered else fg_muted

            ir = QRectF(rect.center().x() - 6.5, rect.center().y() - 6.5, 13.0, 13.0)
            _draw_board_header_icon(p, icon_map[key], ir, ic)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            hit = self._hit_btn(event.pos())
            if hit:
                self.action_triggered.emit(hit)
                event.accept()
                return
            self._dragging = True
            self._drag_last_global = event.globalPos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            now = event.globalPos()
            delta = now - self._drag_last_global
            self._drag_last_global = now
            self.drag_delta.emit(delta)
            event.accept()
            return
        hit = self._hit_btn(event.pos())
        if hit != self._hover_key:
            self._hover_key = hit
            self.update()
        if hit:
            from i18n import t

            self.setCursor(Qt.PointingHandCursor)
            tips = {
                "import": t("board_add_images", self._lang),
                "capture": t("board_capture_to_board", self._lang),
                "pack": t("board_pack_grid", self._lang),
                "fit": t("board_fit_view", self._lang),
                "save": t("board_save_file", self._lang),
                "pin": t("board_always_on_top", self._lang),
                "close": t("board_close", self._lang),
            }
            self.setToolTip(tips.get(hit, ""))
        else:
            self.setCursor(Qt.OpenHandCursor)
            self.setToolTip("")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self.setCursor(Qt.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_key = ""
        self.setCursor(Qt.ArrowCursor)
        self.update()
        super().leaveEvent(event)


class RefBoardWindow(QWidget):
    """PureRef 风格无限参考图画板主窗口。"""

    ask_ai_requested = pyqtSignal(list)
    pop_pin_requested = pyqtSignal(str)
    capture_to_board_requested = pyqtSignal()

    def __init__(
        self,
        config_path: Path,
        *,
        lang: str = "zh",
        is_light: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._config_path = Path(config_path).resolve()
        self._autosave_path = resolve_autosave_path(self._config_path)
        self._current_file: Optional[Path] = None
        self._lang = "en" if lang == "en" else "zh"
        self._is_light = bool(is_light)
        self._always_on_top = True
        self._opacity = 1.0
        self._z_counter = 1.0
        self._dirty = False
        self._autosave_loaded = False
        self._active_menu: Optional[CompactContextMenu] = None

        # 非阻塞边缘/角落缩放状态
        self._resize_edge = ""
        self._resize_start_global = QPoint()
        self._resize_start_geo = QRect()

        self._toast_text = ""
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._clear_toast)

        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(1200)
        self._autosave_timer.timeout.connect(self.flush_autosave)

        self.setWindowFlags(
            Qt.Window
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
        )
        self.setMinimumSize(MIN_BOARD_W, MIN_BOARD_H)
        self.resize(920, 620)
        self.setMouseTracking(True)

        self.scene = QGraphicsScene(QRectF(-50000, -50000, 100000, 100000), self)
        self.view = RefBoardView(self.scene, is_light=self._is_light, parent=self)
        self.view.files_dropped.connect(self._on_files_dropped)
        self.view.qref_dropped.connect(lambda p: self.open_qref_file(Path(p)))
        self.view.zoom_changed.connect(lambda z: self._show_toast(f"{int(round(z * 100))}%", 900))
        self.view.context_requested.connect(self._open_context_menu)

        self.header = _BoardHeaderBar(lang=self._lang, is_light=self._is_light, parent=self)
        self.header.action_triggered.connect(self._on_header_action)
        self.header.drag_delta.connect(lambda d: self.move(self.pos() + d))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.view, 1)

        self._sync_header()

    @property
    def item_count(self) -> int:
        return len(self.all_image_items())

    @property
    def always_on_top(self) -> bool:
        return self._always_on_top

    @property
    def board_opacity(self) -> float:
        return self._opacity

    def all_image_items(self) -> List[RefPixmapItem]:
        items = [it for it in self.scene.items() if isinstance(it, RefPixmapItem)]
        items.sort(key=lambda x: x.zValue())
        return items

    def selected_image_items(self) -> List[RefPixmapItem]:
        items = [it for it in self.scene.selectedItems() if isinstance(it, RefPixmapItem)]
        items.sort(key=lambda x: x.zValue())
        return items

    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "zh"
        self._sync_header()
        self.view.viewport().update()

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self.view.set_theme(self._is_light)
        self.header.set_state(is_light=self._is_light)
        self.update()

    def _sync_header(self) -> None:
        title = self._current_file.stem if self._current_file is not None else ""
        self.header.set_state(
            title=title,
            count=self.item_count,
            pinned=self._always_on_top,
            lang=self._lang,
            is_light=self._is_light,
        )

    def _show_toast(self, text: str, duration_ms: int = 1200) -> None:
        self._toast_text = text
        self._toast_timer.start(duration_ms)
        self.view.viewport().update()

    def _clear_toast(self) -> None:
        self._toast_text = ""
        self.view.viewport().update()

    def _mark_dirty(self) -> None:
        self._dirty = True
        self._sync_header()
        self.view.viewport().update()
        self._autosave_timer.start()

    def ensure_autosave_loaded(self) -> None:
        if self._autosave_loaded:
            return
        self._autosave_loaded = True
        if self._autosave_path.is_file():
            try:
                self._load_from_qref(self._autosave_path, set_as_current=False, show_toast=False)
            except Exception:
                pass

    def open_board(self) -> None:
        self.ensure_autosave_loaded()
        self.show()
        self.raise_()
        self.activateWindow()

    def set_always_on_top(self, enabled: bool, *, show_toast: bool = True) -> None:
        self._always_on_top = bool(enabled)
        was_visible = self.isVisible()
        flags = Qt.Window | Qt.FramelessWindowHint
        if self._always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if was_visible:
            self.show()
            self.raise_()
        self._sync_header()
        self._mark_dirty()
        if show_toast:
            from i18n import t

            self._show_toast(t("pin_on_hud" if self._always_on_top else "pin_off_hud", self._lang), 950)

    def set_board_opacity(self, opacity: float, *, show_toast: bool = True) -> None:
        self._opacity = clamp_pin_opacity(opacity)
        self.setWindowOpacity(self._opacity)
        self._mark_dirty()
        if show_toast:
            from i18n import t

            self._show_toast(f"{t('pin_opacity', self._lang)} {int(round(self._opacity * 100))}%", 950)

    def add_image_from_bytes(
        self,
        raw_bytes: bytes,
        *,
        fallback_ext: str = ".png",
        scene_pos: Optional[QPointF] = None,
        select_item: bool = True,
    ) -> Optional[RefPixmapItem]:
        pix = QPixmap()
        if not pix.loadFromData(raw_bytes) or pix.isNull():
            return None
        item_id = new_item_id()
        ext = detect_image_extension(raw_bytes, fallback_ext=fallback_ext)
        asset_name = f"images/{item_id}{ext}"

        # 若图片分辨率过高，初始按适中视觉宽度（≤ 460px）缩放，画布依然保留原图全分辨率
        init_scale = 1.0
        if pix.width() > 460:
            init_scale = 460.0 / float(pix.width())

        item = RefPixmapItem(
            item_id=item_id,
            asset_name=asset_name,
            pixmap=pix,
            raw_bytes=raw_bytes,
            scale=init_scale,
        )
        self._z_counter += 1.0
        item.setZValue(self._z_counter)
        item.changed.connect(self._mark_dirty)

        if scene_pos is None:
            center = self.view.mapToScene(self.view.viewport().rect().center())
            # 若已有图片，轻微错开摆放避免完全重叠
            offset = (self.item_count % 6) * 26.0
            pos = QPointF(center.x() - pix.width() * 0.5 + offset, center.y() - pix.height() * 0.5 + offset)
        else:
            pos = QPointF(scene_pos.x() - pix.width() * 0.5, scene_pos.y() - pix.height() * 0.5)

        item.setPos(pos)
        self.scene.addItem(item)
        if select_item:
            self.scene.clearSelection()
            item.setSelected(True)
        self._mark_dirty()
        return item

    def add_image_from_path(
        self,
        path: str | Path,
        *,
        scene_pos: Optional[QPointF] = None,
        select_item: bool = True,
    ) -> Optional[RefPixmapItem]:
        fp = Path(path)
        if not fp.is_file():
            return None
        try:
            data = fp.read_bytes()
        except OSError:
            return None
        return self.add_image_from_bytes(data, fallback_ext=fp.suffix.lower(), scene_pos=scene_pos, select_item=select_item)

    def add_image_from_pixmap(
        self,
        pixmap: QPixmap,
        *,
        scene_pos: Optional[QPointF] = None,
        select_item: bool = True,
    ) -> Optional[RefPixmapItem]:
        if pixmap.isNull():
            return None
        return self.add_image_from_bytes(
            _pixmap_to_png_bytes(pixmap),
            fallback_ext=".png",
            scene_pos=scene_pos,
            select_item=select_item,
        )

    def _on_files_dropped(self, paths: List[str], scene_pos: QPointF) -> None:
        from i18n import t

        added: List[RefPixmapItem] = []
        for idx, fp in enumerate(paths):
            offset_pt = QPointF(scene_pos.x() + idx * 24.0, scene_pos.y() + idx * 24.0)
            it = self.add_image_from_path(fp, scene_pos=offset_pt, select_item=False)
            if it is not None:
                added.append(it)
        if added:
            self.scene.clearSelection()
            for it in added:
                it.setSelected(True)
            if len(added) >= 2:
                self.pack_grid(items=added, show_toast=False)
            self._show_toast(t("board_added_toast", self._lang, count=len(added)))

    def paste_from_clipboard(self) -> int:
        from i18n import t

        cb = QApplication.clipboard()
        if cb is None:
            return 0
        md = cb.mimeData()
        count = 0
        if md is not None and md.hasUrls():
            for url in md.urls():
                if url.isLocalFile():
                    fp = Path(url.toLocalFile())
                    if fp.is_file() and fp.suffix.lower() in SUPPORTED_IMAGE_SUFFIXES:
                        if self.add_image_from_path(fp) is not None:
                            count += 1
        if count == 0:
            pix = cb.pixmap()
            if not pix.isNull():
                if self.add_image_from_pixmap(pix) is not None:
                    count = 1
        if count > 0:
            self._show_toast(t("board_added_toast", self._lang, count=count))
        return count

    def pack_grid(self, *, items: Optional[Sequence[RefPixmapItem]] = None, show_toast: bool = True) -> None:
        from i18n import t

        targets = list(items) if items is not None else (
            self.selected_image_items() if len(self.selected_image_items()) >= 2 else self.all_image_items()
        )
        if not targets:
            return

        # 计算所有目标当前场景包围盒的视觉尺寸和整体中心
        bounds = [it.sceneBoundingRect() for it in targets]
        union = bounds[0]
        for b in bounds[1:]:
            union = union.united(b)
        center = (union.center().x(), union.center().y())

        sizes = [(b.width(), b.height()) for b in bounds]
        coords = compute_pack_grid_layout(sizes, spacing=24.0, origin=center)
        for it, b, (tx, ty) in zip(targets, bounds, coords):
            dx = tx - b.left()
            dy = ty - b.top()
            it.setPos(it.pos() + QPointF(dx, dy))

        self._mark_dirty()
        if show_toast:
            self._show_toast(t("board_packed_toast", self._lang))

    def fit_view(self, *, selected_only: bool = False) -> None:
        targets = self.selected_image_items() if selected_only else (self.selected_image_items() or self.all_image_items())
        if not targets:
            self.view.resetTransform()
            self.view.centerOn(0.0, 0.0)
            return
        union = targets[0].sceneBoundingRect()
        for it in targets[1:]:
            union = union.united(it.sceneBoundingRect())
        margin = max(40.0, min(union.width(), union.height()) * 0.08)
        self.view.fitInView(union.adjusted(-margin, -margin, margin, margin), Qt.KeepAspectRatio)

    def delete_selected(self) -> int:
        selected = self.selected_image_items()
        for it in selected:
            self.scene.removeItem(it)
        if selected:
            self._mark_dirty()
        return len(selected)

    def bring_selected_to_front(self) -> None:
        for it in self.selected_image_items():
            self._z_counter += 1.0
            it.setZValue(self._z_counter)
        if self.selected_image_items():
            self._mark_dirty()

    def send_selected_to_back(self) -> None:
        all_items = self.all_image_items()
        if not all_items:
            return
        min_z = min(it.zValue() for it in all_items)
        for idx, it in enumerate(self.selected_image_items(), start=1):
            it.setZValue(min_z - idx)
        if self.selected_image_items():
            self._mark_dirty()

    def _export_items_to_temp_paths(self, items: Sequence[RefPixmapItem]) -> List[str]:
        export_dir = Path(tempfile.gettempdir()) / "QuickAsk" / "refboard_export"
        export_dir.mkdir(parents=True, exist_ok=True)
        out: List[str] = []
        for it in items:
            ext = detect_image_extension(it.raw_bytes)
            fp = export_dir / f"{it.item_id}{ext}"
            fp.write_bytes(it.raw_bytes)
            out.append(str(fp))
        return out

    def send_selected_to_ai(self) -> List[str]:
        targets = self.selected_image_items() or self.all_image_items()[:1]
        if not targets:
            return []
        paths = self._export_items_to_temp_paths(targets)
        if paths:
            self.ask_ai_requested.emit(paths)
        return paths

    def pop_selected_as_pins(self) -> List[str]:
        targets = self.selected_image_items()
        if not targets:
            return []
        paths = self._export_items_to_temp_paths(targets)
        for p in paths:
            self.pop_pin_requested.emit(p)
        return paths

    def copy_selected_image(self) -> bool:
        from i18n import t

        targets = self.selected_image_items()
        if not targets:
            return False
        cb = QApplication.clipboard()
        if cb is None:
            return False
        cb.setPixmap(targets[-1].pixmap_copy)
        self._show_toast(t("pin_copied", self._lang), 950)
        return True

    def build_document_snapshot(self) -> Tuple[RefBoardDocument, Dict[str, bytes]]:
        center = self.view.mapToScene(self.view.viewport().rect().center())
        geo = self.geometry()
        items = self.all_image_items()
        models = [it.to_model() for it in items]
        blobs = {it.asset_name: it.raw_bytes for it in items}
        doc = RefBoardDocument(
            view_center_x=center.x(),
            view_center_y=center.y(),
            view_zoom=self.view.zoom_factor,
            window_geometry=(geo.x(), geo.y(), geo.width(), geo.height()),
            window_opacity=self._opacity,
            always_on_top=self._always_on_top,
            items=models,
        )
        return doc, blobs

    def save_to_qref(self, target: Path, *, set_as_current: bool = True, show_toast: bool = True) -> Path:
        from i18n import t

        doc, blobs = self.build_document_snapshot()
        saved = save_qref(target, doc, blobs)
        if set_as_current:
            self._current_file = saved
        self._dirty = False
        self._sync_header()
        if show_toast:
            self._show_toast(t("board_saved_toast", self._lang, name=saved.name), 1500)
        return saved

    def flush_autosave(self) -> None:
        self._autosave_timer.stop()
        if not self._dirty and self._autosave_path.is_file():
            return
        try:
            self.save_to_qref(self._autosave_path, set_as_current=False, show_toast=False)
        except Exception:
            pass

    def _load_from_qref(self, source: Path, *, set_as_current: bool = True, show_toast: bool = True) -> None:
        from i18n import t

        doc, blobs, _warnings = load_qref(source)
        self.clear_board(reset_file=False, mark_dirty=False)

        max_z = 1.0
        for m in doc.items:
            raw = blobs.get(m.asset_name)
            if not raw:
                continue
            pix = QPixmap()
            if not pix.loadFromData(raw) or pix.isNull():
                continue
            item = RefPixmapItem(
                item_id=m.item_id,
                asset_name=m.asset_name,
                pixmap=pix,
                raw_bytes=raw,
                scale=m.scale,
                rotation=m.rotation,
                flip_x=m.flip_x,
                flip_y=m.flip_y,
            )
            item.setPos(m.x, m.y)
            item.setZValue(m.z)
            item.changed.connect(self._mark_dirty)
            self.scene.addItem(item)
            max_z = max(max_z, m.z)

        self._z_counter = max_z + 1.0
        self._opacity = clamp_pin_opacity(doc.window_opacity)
        self.setWindowOpacity(self._opacity)
        if doc.window_geometry is not None:
            gx, gy, gw, gh = doc.window_geometry
            self.resize(max(MIN_BOARD_W, gw), max(MIN_BOARD_H, gh))
            # 确保恢复的窗口仍在任意可见屏幕内
            screen = QGuiApplication.screenAt(QPoint(gx + gw // 2, gy + gh // 2))
            if screen is not None:
                self.move(gx, gy)
        self.view.resetTransform()
        self.view.set_zoom(doc.view_zoom)
        self.view.centerOn(doc.view_center_x, doc.view_center_y)

        if set_as_current:
            self._current_file = Path(source).resolve()
        self._dirty = False
        self._sync_header()
        if show_toast:
            self._show_toast(t("board_opened_toast", self._lang, name=Path(source).name), 1500)

    def open_qref_file(self, path: Path) -> None:
        self._load_from_qref(path, set_as_current=True, show_toast=True)
        self._mark_dirty()

    def clear_board(self, *, reset_file: bool = True, mark_dirty: bool = True) -> None:
        for it in self.all_image_items():
            self.scene.removeItem(it)
        self._z_counter = 1.0
        if reset_file:
            self._current_file = None
        if mark_dirty:
            self._mark_dirty()
        else:
            self._sync_header()

    def import_images_dialog(self) -> None:
        from i18n import t

        files, _ = QFileDialog.getOpenFileNames(
            self,
            t("board_pick_images_title", self._lang),
            "",
            t("board_images_filter", self._lang),
        )
        if files:
            center = self.view.mapToScene(self.view.viewport().rect().center())
            self._on_files_dropped(files, center)

    def open_qref_dialog(self) -> None:
        from i18n import t

        fp, _ = QFileDialog.getOpenFileName(
            self,
            t("board_open_dialog_title", self._lang),
            "",
            t("board_qref_filter", self._lang),
        )
        if fp:
            self.open_qref_file(Path(fp))

    def save_qref_dialog(self, *, force_prompt: bool = False) -> None:
        from i18n import t

        if not force_prompt and self._current_file is not None:
            self.save_to_qref(self._current_file, set_as_current=True, show_toast=True)
            return
        default_name = str(self._current_file) if self._current_file else f"QuickAsk_Board{QREF_EXTENSION}"
        fp, _ = QFileDialog.getSaveFileName(
            self,
            t("board_save_dialog_title", self._lang),
            default_name,
            t("board_qref_filter", self._lang),
        )
        if not fp:
            return
        target = Path(fp)
        if target.suffix.lower() != QREF_EXTENSION:
            target = target.with_suffix(QREF_EXTENSION)
        self.save_to_qref(target, set_as_current=True, show_toast=True)

    def _on_header_action(self, key: str) -> None:
        if key == "import":
            self.import_images_dialog()
        elif key == "capture":
            self.capture_to_board_requested.emit()
        elif key == "pack":
            self.pack_grid()
        elif key == "fit":
            self.fit_view()
        elif key == "save":
            self.save_qref_dialog(force_prompt=False)
        elif key == "pin":
            self.set_always_on_top(not self._always_on_top)
        elif key == "close":
            self.flush_autosave()
            self.hide()

    def build_context_menu(self, hit_item: Optional[object] = None) -> CompactContextMenu:
        from i18n import t

        on_item = isinstance(hit_item, RefPixmapItem)
        if on_item and not hit_item.isSelected():
            self.scene.clearSelection()
            hit_item.setSelected(True)

        selected = self.selected_image_items()
        if on_item and selected:
            rows = [
                MenuRowSpec("action", t("board_ask_ai", self._lang), icon="ask", shortcut="Enter", accent=True, callback=self.send_selected_to_ai),
                MenuRowSpec("action", t("board_pop_pin", self._lang), icon="pin", callback=self.pop_selected_as_pins),
                MenuRowSpec("separator"),
                MenuRowSpec("action", t("pin_copy", self._lang), icon="copy", shortcut="Ctrl+C", callback=self.copy_selected_image),
                MenuRowSpec("action", t("board_bring_front", self._lang), icon="layer_up", callback=self.bring_selected_to_front),
                MenuRowSpec("action", t("board_send_back", self._lang), icon="layer_down", callback=self.send_selected_to_back),
                MenuRowSpec("separator"),
                MenuRowSpec("action", t("board_rotate_cw", self._lang), icon="rotate", shortcut="R", callback=lambda: self._transform_selected("rotate")),
                MenuRowSpec("action", t("board_flip_h", self._lang), icon="flip_h", shortcut="H", callback=lambda: self._transform_selected("flip_h")),
                MenuRowSpec("action", t("board_flip_v", self._lang), icon="flip_v", shortcut="V", callback=lambda: self._transform_selected("flip_v")),
                MenuRowSpec("action", t("board_reset_transform", self._lang), icon="reset", callback=lambda: self._transform_selected("reset")),
                MenuRowSpec("action", t("board_pack_grid", self._lang), icon="grid", shortcut="G", callback=self.pack_grid),
                MenuRowSpec("separator"),
                MenuRowSpec("action", t("board_delete_selected", self._lang), icon="trash", shortcut="Del", danger=True, callback=self.delete_selected),
            ]
        else:
            opacity_segments = [
                (f"{pct}", abs(self._opacity - pct / 100.0) < 0.08, (lambda v=pct / 100.0: self.set_board_opacity(v)))
                for pct in (100, 80, 60, 40)
            ]
            rows = [
                MenuRowSpec("action", t("board_paste", self._lang), icon="copy", shortcut="Ctrl+V", accent=True, callback=self.paste_from_clipboard),
                MenuRowSpec("action", t("board_add_images", self._lang), icon="open", callback=self.import_images_dialog),
                MenuRowSpec("action", t("board_pack_grid", self._lang), icon="grid", shortcut="G", callback=self.pack_grid),
                MenuRowSpec("action", t("board_fit_view", self._lang), icon="reset", shortcut="F", callback=self.fit_view),
                MenuRowSpec("separator"),
                MenuRowSpec("action", t("board_open_file", self._lang), icon="open", shortcut="Ctrl+O", callback=self.open_qref_dialog),
                MenuRowSpec("action", t("board_save_file", self._lang), icon="save", shortcut="Ctrl+S", callback=lambda: self.save_qref_dialog(force_prompt=True)),
                MenuRowSpec("action", t("board_new_board", self._lang), icon="board", callback=self.clear_board),
                MenuRowSpec("separator"),
                MenuRowSpec(
                    "toggle",
                    t("board_always_on_top", self._lang),
                    icon="pin",
                    checked=self._always_on_top,
                    callback=lambda: self.set_always_on_top(not self._always_on_top),
                ),
                MenuRowSpec("segments", t("pin_opacity", self._lang), icon="opacity", segments=opacity_segments),
                MenuRowSpec("separator"),
                MenuRowSpec("action", t("board_close", self._lang), icon="close", shortcut="Esc", danger=True, callback=self.hide),
            ]
        return CompactContextMenu(rows, is_light=self._is_light)

    def _open_context_menu(self, global_pos: QPoint, hit_item: object) -> None:
        self._active_menu = self.build_context_menu(hit_item)
        self._active_menu.popup_at(global_pos)

    def _transform_selected(self, op: str) -> None:
        for it in self.selected_image_items():
            if op == "rotate":
                it.rotate_by(90.0)
            elif op == "flip_h":
                it.toggle_flip_x()
            elif op == "flip_v":
                it.toggle_flip_y()
            elif op == "reset":
                it.reset_transform_state()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if mods & Qt.ControlModifier:
            if key == Qt.Key_V:
                self.paste_from_clipboard()
                return
            if key == Qt.Key_A:
                for it in self.all_image_items():
                    it.setSelected(True)
                return
            if key == Qt.Key_C:
                self.copy_selected_image()
                return
            if key == Qt.Key_S:
                self.save_qref_dialog(force_prompt=bool(mods & Qt.ShiftModifier))
                return
            if key == Qt.Key_O:
                self.open_qref_dialog()
                return

        if key in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_selected()
            return
        if key == Qt.Key_R:
            self._transform_selected("rotate")
            return
        if key == Qt.Key_H:
            self._transform_selected("flip_h")
            return
        if key == Qt.Key_V:
            self._transform_selected("flip_v")
            return
        if key == Qt.Key_G:
            self.pack_grid()
            return
        if key == Qt.Key_F:
            self.fit_view()
            return
        if key == Qt.Key_P:
            self.set_always_on_top(not self._always_on_top)
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if self.selected_image_items():
                self.send_selected_to_ai()
                return
        if key == Qt.Key_Escape:
            if self.selected_image_items():
                self.scene.clearSelection()
                return
            self.flush_autosave()
            self.hide()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # 无边框四边与角落非阻塞缩放（绝不使用 WM_NCLBUTTONDOWN）
    # ------------------------------------------------------------------
    def _detect_resize_edge(self, pos: QPoint) -> str:
        x, y, w, h = pos.x(), pos.y(), self.width(), self.height()
        left = x <= RESIZE_EDGE
        right = x >= w - RESIZE_EDGE
        top = y <= RESIZE_EDGE
        bottom = y >= h - RESIZE_EDGE
        if bottom and right:
            return "br"
        if bottom and left:
            return "bl"
        if top and right:
            return "tr"
        if top and left:
            return "tl"
        if right:
            return "r"
        if bottom:
            return "b"
        if left:
            return "l"
        if top:
            return "t"
        return ""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            edge = self._detect_resize_edge(event.pos())
            if edge:
                self._resize_edge = edge
                self._resize_start_global = event.globalPos()
                self._resize_start_geo = self.geometry()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._resize_edge:
            delta = event.globalPos() - self._resize_start_global
            g = QRect(self._resize_start_geo)
            if "r" in self._resize_edge:
                g.setRight(max(g.left() + MIN_BOARD_W, g.right() + delta.x()))
            if "b" in self._resize_edge:
                g.setBottom(max(g.top() + MIN_BOARD_H, g.bottom() + delta.y()))
            if "l" in self._resize_edge:
                new_left = min(g.right() - MIN_BOARD_W, g.left() + delta.x())
                g.setLeft(new_left)
            if "t" in self._resize_edge:
                new_top = min(g.bottom() - MIN_BOARD_H, g.top() + delta.y())
                g.setTop(new_top)
            self.setGeometry(g)
            event.accept()
            return
        edge = self._detect_resize_edge(event.pos())
        cursors = {
            "tl": Qt.SizeFDiagCursor,
            "br": Qt.SizeFDiagCursor,
            "tr": Qt.SizeBDiagCursor,
            "bl": Qt.SizeBDiagCursor,
            "l": Qt.SizeHorCursor,
            "r": Qt.SizeHorCursor,
            "t": Qt.SizeVerCursor,
            "b": Qt.SizeVerCursor,
        }
        self.setCursor(cursors.get(edge, Qt.ArrowCursor))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton and self._resize_edge:
            self._resize_edge = ""
            self._mark_dirty()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        border = QColor(15, 23, 42, 34) if self._is_light else QColor(255, 255, 255, 30)
        p.setPen(QPen(border, 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRect(0, 0, self.width() - 1, self.height() - 1)

    def closeEvent(self, event) -> None:
        self.flush_autosave()
        if self._active_menu is not None:
            try:
                self._active_menu.close()
            except Exception:
                pass
            self._active_menu = None
        super().closeEvent(event)


# 将空态提示与状态 Toast 直接绘在 QGraphicsView 前景层，确保永远显示在画布最上层且零事件阻挡
def _view_draw_foreground(self: RefBoardView, painter: QPainter, _rect: QRectF) -> None:
    parent = self.parent()
    if not isinstance(parent, RefBoardWindow):
        return
    from i18n import t

    painter.save()
    painter.resetTransform()
    painter.setRenderHint(QPainter.Antialiasing, True)
    vw, vh = float(self.viewport().width()), float(self.viewport().height())

    if parent.item_count == 0:
        title_col = QColor(15, 23, 42, 115) if parent._is_light else QColor(226, 232, 240, 128)
        sub_col = QColor(15, 23, 42, 72) if parent._is_light else QColor(148, 163, 184, 96)
        ft = QFont("Microsoft YaHei UI", 11)
        ft.setWeight(QFont.Medium)
        painter.setFont(ft)
        painter.setPen(title_col)
        painter.drawText(QRectF(24.0, vh * 0.5 - 28.0, vw - 48.0, 26.0), Qt.AlignCenter, t("board_empty_hint", parent._lang))

        fs = QFont("Microsoft YaHei UI", 9)
        painter.setFont(fs)
        painter.setPen(sub_col)
        painter.drawText(QRectF(24.0, vh * 0.5 + 2.0, vw - 48.0, 22.0), Qt.AlignCenter, t("board_empty_sub", parent._lang))

    if parent._toast_text:
        ftoast = QFont("Microsoft YaHei UI", 9)
        ftoast.setWeight(QFont.Medium)
        painter.setFont(ftoast)
        fm = QFontMetrics(ftoast)
        tw = fm.horizontalAdvance(parent._toast_text) + 20.0  # 左10 右10
        th = fm.height() + 10.0  # 上5 下5 (严格 2:1)
        pill = QRectF((vw - tw) * 0.5, vh - th - 14.0, tw, th)
        bg = QColor(15, 23, 42, 220) if parent._is_light else QColor(20, 22, 28, 236)
        bd = QColor(255, 255, 255, 32)
        painter.setBrush(bg)
        painter.setPen(QPen(bd, 1.0))
        painter.drawRoundedRect(pill, 7.0, 7.0)
        painter.setPen(QColor("#F1F5F9"))
        painter.drawText(pill, Qt.AlignCenter, parent._toast_text)

    painter.restore()


RefBoardView.drawForeground = _view_draw_foreground  # type: ignore[method-assign]
