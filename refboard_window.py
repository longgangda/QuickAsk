# -*- coding: utf-8 -*-
"""QuickAsk PureRef 风格无限参考图画板窗口（RefBoardWindow）。

特点：
- 纯 PyQt5 原生 QGraphicsView + QGraphicsScene 无限画布，零额外第三方依赖；
- FullViewportUpdate 整页无残影渲染 + 自定义极简半透明框选，彻底杜绝 Qt 原生 RubberBand 条纹 Bug；
- 符合直觉的顺手交互：左键拖图片移图、左键拖空白移画布、右键拖任意位置移整个窗口（原地右键弹菜单）、
  Shift+左键框选多图、中键/空格兼容平移、光标中心滚轮缩放；
- 100% 沉浸无边画布 + 自动隐藏悬浮胶囊工具条（2:1 留白、主界面同款激活图钉、即时悬浮名称+快捷键提示）；
- 精确按图片真实边缘紧凑智能排版（10px 间距）、首次默认 1/4 屏大小、自包含 .qref 工程读写与 AI 桥接。
"""

from __future__ import annotations

import base64
import html as html_lib
import math
from pathlib import Path
import re
import tempfile
import time
from typing import Dict, List, Optional, Sequence, Tuple
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from PyQt6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QPoint, QPointF, QRect, QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QImage,
    QImageReader,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTransform,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMessageBox,
    QFrame,
    QGraphicsObject,
    QGraphicsScene,
    QGraphicsView,
    QStyleOptionGraphicsItem,
    QVBoxLayout,
    QWidget,
)

from ui_corners import nested_radius, smooth_rect
from pin_window import CompactContextMenu, InstantHoverTip, MenuRowSpec, clamp_pin_opacity, draw_compact_icon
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

RESIZE_EDGE = 6
MIN_BOARD_W = 360
MIN_BOARD_H = 240
MIN_ZOOM = 0.05
MAX_ZOOM = 16.0
MIN_ITEM_SCALE = 0.02
MAX_ITEM_SCALE = 40.0
MAX_INIT_IMG_W = 460.0
MAX_INIT_IMG_H = 560.0
MAX_WEB_IMAGE_BYTES = 25 * 1024 * 1024  # 网页拖图单张最大 25MB 保护
WEB_IMAGE_FETCH_TIMEOUT_SEC = 10.0
_WEB_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_DATA_IMAGE_RE = re.compile(r"^data:image/[a-zA-Z0-9.+-]+;base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)
_IMG_TAG_RE = re.compile(r"<(?:img|source)\b[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(r"""([a-zA-Z0-9_-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""")
_CSS_URL_RE = re.compile(r"""background(?:-image)?\s*:[^;]*url\(\s*['"]?([^'")\s]+)['"]?\s*\)""", re.IGNORECASE)
_SOURCE_URL_RE = re.compile(r"SourceURL\s*:\s*(https?://[^\s<>\"']+)", re.IGNORECASE)
_HREF_URL_RE = re.compile(r"""href\s*=\s*["'](https?://[^"']+)["']""", re.IGNORECASE)


def decode_data_image_url(url: str) -> Optional[bytes]:
    """解码浏览器拖放常见内联 data:image/...;base64,... 数据，非法或超大返回 None。"""
    m = _DATA_IMAGE_RE.match((url or "").strip())
    if not m:
        return None
    b64_payload = re.sub(r"\s+", "", m.group(1))
    if len(b64_payload) > int(MAX_WEB_IMAGE_BYTES * 1.4):
        return None
    try:
        raw = base64.b64decode(b64_payload, validate=False)
    except Exception:
        return None
    return raw if raw and len(raw) <= MAX_WEB_IMAGE_BYTES else None


def _normalize_web_url(raw_url: str, base_url: str = "") -> str:
    u = html_lib.unescape((raw_url or "").strip())
    if not u:
        return ""
    if u.lower().startswith("data:image/"):
        return u
    if u.startswith("//"):
        u = "https:" + u
    elif base_url and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", u):
        u = urllib.parse.urljoin(base_url, u)
    parsed = urllib.parse.urlparse(u)
    if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
        return u
    return ""


def _pick_best_srcset_url(srcset: str, base_url: str = "") -> str:
    best_url = ""
    best_score = -1.0
    for part in (srcset or "").split(","):
        tokens = part.strip().split()
        if not tokens:
            continue
        cand = _normalize_web_url(tokens[0], base_url)
        if not cand:
            continue
        score = 1.0
        if len(tokens) >= 2:
            desc = tokens[1].lower()
            try:
                if desc.endswith("w"):
                    score = float(desc[:-1])
                elif desc.endswith("x"):
                    score = float(desc[:-1]) * 1000.0
            except ValueError:
                score = 1.0
        if score >= best_score:
            best_score = score
            best_url = cand
    return best_url


def extract_dropped_web_image_candidates(
    html_text: str = "",
    urls: Sequence[str] = (),
    plain_text: str = "",
) -> Tuple[List[str], str]:
    """从浏览器拖放的 HTML / URL 列表 / 纯文本中提取候选图片地址列表与 Referer。"""
    referer = ""
    raw_urls = [str(u or "").strip() for u in (urls or ()) if str(u or "").strip()]
    for u in raw_urls:
        if u.lower().startswith(("http://", "https://")):
            referer = u
            break
    if not referer and html_text:
        ms = _SOURCE_URL_RE.search(html_text)
        if ms:
            referer = ms.group(1).strip()
        else:
            mh = _HREF_URL_RE.search(html_text)
            if mh:
                referer = html_lib.unescape(mh.group(1).strip())

    candidates: List[str] = []

    def _add(val: str) -> None:
        norm = _normalize_web_url(val, referer)
        if norm and norm not in candidates:
            candidates.append(norm)

    # 1. 优先从 HTML 的 <img> / <source> 标签提取真实图片地址（适配 VCG、Pinterest 等外层包 <a> 的图库）
    if html_text:
        for tag_m in _IMG_TAG_RE.finditer(html_text):
            tag = tag_m.group(0)
            attrs: Dict[str, str] = {}
            for am in _ATTR_RE.finditer(tag):
                k = am.group(1).lower()
                v = am.group(2) if am.group(2) is not None else (am.group(3) if am.group(3) is not None else am.group(4))
                attrs[k] = v or ""
            for key in ("srcset", "data-srcset"):
                if attrs.get(key):
                    _add(_pick_best_srcset_url(attrs[key], referer))
            for key in ("data-original", "data-src", "data-lazy-src", "data-actualsrc", "src"):
                if attrs.get(key):
                    _add(attrs[key])
        if not candidates:
            for cm in _CSS_URL_RE.finditer(html_text):
                _add(cm.group(1))

    # 2. 补充拖入的直接图片 URL 或文本 URL（支持直接拖图片直链 / 地址栏图片链接）
    for u in raw_urls:
        _add(u)
    pt = (plain_text or "").strip()
    if pt and ("\n" not in pt) and (pt.lower().startswith(("http://", "https://", "data:image/")) or pt.startswith("//")):
        _add(pt)

    return candidates[:6], referer


def _is_valid_image_bytes(raw: bytes) -> bool:
    """线程安全校验字节流是否为有效位图（使用 QImage 而非 GUI 专属 QPixmap）。"""
    if not raw or len(raw) < 12 or len(raw) > MAX_WEB_IMAGE_BYTES:
        return False
    buf = QBuffer()
    buf.setData(QByteArray(raw))
    buf.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buf)
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    img = reader.read()
    return (not img.isNull()) and img.width() > 0 and img.height() > 0


def fetch_web_image_bytes(
    candidates: Sequence[str],
    referer: str = "",
    *,
    timeout_sec: float = WEB_IMAGE_FETCH_TIMEOUT_SEC,
) -> Optional[bytes]:
    """按候选顺序后台抓取网页图片字节（带浏览器 UA/Referer、403 无 Referer 重试、25MB 限流与图像校验）。"""
    for cand in candidates:
        if not cand:
            continue
        if cand.lower().startswith("data:image/"):
            decoded = decode_data_image_url(cand)
            if decoded and _is_valid_image_bytes(decoded):
                return decoded
            continue
        parsed = urllib.parse.urlparse(cand)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            continue

        # 构造 Referer 尝试序列：优先带来源页/目标源 Referer，若被 CDN 拒绝(403)再尝试不带 Referer
        referer_trials: List[str] = []
        if referer and referer.lower().startswith(("http://", "https://")):
            referer_trials.append(referer)
        origin_ref = f"{parsed.scheme}://{parsed.netloc}/"
        if origin_ref not in referer_trials:
            referer_trials.append(origin_ref)
        referer_trials.append("")

        for ref in referer_trials:
            headers = {
                "User-Agent": _WEB_USER_AGENT,
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            }
            if ref:
                headers["Referer"] = ref
            req = urllib.request.Request(cand, headers=headers, method="GET")
            host = (parsed.hostname or "").lower()
            is_loopback = host in ("localhost", "127.0.0.1", "::1")
            opener = (
                urllib.request.build_opener(urllib.request.ProxyHandler({}))
                if is_loopback
                else urllib.request.build_opener()
            )
            try:
                with opener.open(req, timeout=timeout_sec) as resp:
                    ctype = str(resp.headers.get("Content-Type") or "").lower()
                    if ctype and ("text/html" in ctype or "application/json" in ctype or "text/plain" in ctype):
                        # 明显返回网页/报错文本，直接跳过下一个候选
                        break
                    chunks: List[bytes] = []
                    total = 0
                    too_big = False
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_WEB_IMAGE_BYTES:
                            too_big = True
                            break
                        chunks.append(chunk)
                    if too_big:
                        break
                    raw = b"".join(chunks)
                    if _is_valid_image_bytes(raw):
                        return raw
                    # 下载成功但非有效图像（如空图/HTML 伪装），换下一个候选
                    break
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    continue
                break
            except Exception:
                break
    return None


class _WebImageFetchWorker(QThread):
    """后台非阻塞抓取拖入的网页图片，防止网络请求卡顿画板界面。"""

    fetched = pyqtSignal(bytes, QPointF)
    failed = pyqtSignal(str)

    def __init__(self, candidates: List[str], referer: str, scene_pos: QPointF, parent=None) -> None:
        super().__init__(parent)
        self._candidates = list(candidates)
        self._referer = referer
        self._scene_pos = QPointF(scene_pos)

    def run(self) -> None:
        if self.isInterruptionRequested():
            return
        raw = fetch_web_image_bytes(self._candidates, self._referer)
        if self.isInterruptionRequested():
            return
        if raw:
            self.fetched.emit(raw, self._scene_pos)
        else:
            self.failed.emit("remote_fetch_failed")
DEFAULT_PACK_SPACING = 10.0
DOCK_TOP_MARGIN = 10
DOCK_HOTZONE_Y = 44
DOCK_AUTO_HIDE_MS = 380
MAX_UNDO_STEPS = 30


def compute_quarter_screen_rect(cursor_pos: Optional[QPoint] = None) -> QRect:
    """计算当前屏幕可用区域的精确 1/4 面积居中窗口矩形（宽 50% × 高 50%）。"""
    screen = None
    if cursor_pos is not None:
        screen = QGuiApplication.screenAt(cursor_pos)
    if screen is None:
        screen = QGuiApplication.screenAt(QCursor.pos())
    if screen is None:
        screen = QGuiApplication.primaryScreen()
    if screen is None:
        return QRect(220, 140, 760, 480)
    avail = screen.availableGeometry()
    w = max(MIN_BOARD_W, int(round(avail.width() * 0.5)))
    h = max(MIN_BOARD_H, int(round(avail.height() * 0.5)))
    w = min(w, avail.width())
    h = min(h, avail.height())
    x = avail.x() + (avail.width() - w) // 2
    y = avail.y() + (avail.height() - h) // 2
    return QRect(x, y, w, h)


def _pixmap_to_png_bytes(pixmap: QPixmap) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buf, "PNG")
    return bytes(buf.data())


def _load_pixmap_with_exif(raw_bytes: bytes) -> QPixmap:
    """解码图片字节并自动应用 JPEG EXIF Orientation 方向校正，防止竖拍照片横躺。"""
    if not raw_bytes:
        return QPixmap()
    ba = QByteArray(raw_bytes)
    buf = QBuffer(ba)
    if buf.open(QIODevice.OpenModeFlag.ReadOnly):
        try:
            reader = QImageReader(buf)
            reader.setAutoTransform(True)
            img = reader.read()
            if not img.isNull():
                return QPixmap.fromImage(img)
        finally:
            buf.close()
    pix = QPixmap()
    if pix.loadFromData(raw_bytes) and not pix.isNull():
        return pix
    return QPixmap()


def _draw_board_dock_icon(painter: QPainter, kind: str, rect: QRectF, color: QColor) -> None:
    """绘制悬浮工具条专属线性图标（复用 draw_compact_icon 并补齐 crop / fit）。"""
    if kind not in ("crop", "fit"):
        draw_compact_icon(painter, kind, rect, color)
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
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
        painter.drawPath(smooth_rect(QRectF(rect.left() + 4.4 * s, rect.top() + 4.4 * s, 4.2 * s, 4.2 * s), 0.8 * s))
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
        self._scale = max(MIN_ITEM_SCALE, min(MAX_ITEM_SCALE, float(scale)))
        self._rot = float(rotation) % 360.0
        self._flip_x = bool(flip_x)
        self._flip_y = bool(flip_y)

        self._handle_mode: str = ""
        self._drag_start_scene = QPointF()
        self._drag_start_center_scene = QPointF()
        self._drag_start_scale = 1.0
        self._drag_start_dist = 1.0
        self._drag_start_angle = 0.0
        self._drag_start_rot = 0.0
        self._move_origin = QPointF()

        self.setFlags(
            QGraphicsObject.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsObject.GraphicsItemFlag.ItemIsMovable
            | QGraphicsObject.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self._apply_transform()

    @property
    def natural_size(self) -> Tuple[int, int]:
        return int(self._w), int(self._h)

    @property
    def pixmap_copy(self) -> QPixmap:
        return QPixmap(self._pixmap)

    def rendered_pixmap(self) -> QPixmap:
        """返回包含当前旋转与水平/垂直镜像效果的高清图像（用于所见即所得复制与弹出贴屏）。"""
        if abs(self._rot) < 0.01 and not self._flip_x and not self._flip_y:
            return QPixmap(self._pixmap)
        tr = QTransform()
        if self._rot:
            tr.rotate(self._rot)
        sx = -1.0 if self._flip_x else 1.0
        sy = -1.0 if self._flip_y else 1.0
        if sx < 0 or sy < 0:
            tr.scale(sx, sy)
        return self._pixmap.transformed(tr, Qt.TransformationMode.SmoothTransformation)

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

    def image_scene_rect(self) -> QRectF:
        """返回纯图片在场景中的真实可视包围盒（完全不含旋转/缩放手柄的额外留白）。"""
        return self.mapRectToScene(QRectF(0.0, 0.0, self._w, self._h))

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
        self._scale = max(MIN_ITEM_SCALE, min(MAX_ITEM_SCALE, float(scale)))
        self._apply_transform()
        self.update()
        self.changed.emit()

    def cancel_interaction(self) -> None:
        """在切窗、失焦、隐藏或按 Esc 时重置未完成的手柄/移动交互状态。"""
        if self._handle_mode:
            self._handle_mode = ""
        self.setCursor(Qt.CursorShape.OpenHandCursor)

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
            u = self._inv_local_px()
            grow = 3.0 * u
            for rect in self._handle_rects_local().values():
                path.addRect(rect.adjusted(-grow, -grow, grow, grow))
        return path

    def paint(self, painter: QPainter, _option: QStyleOptionGraphicsItem, _widget: Optional[QWidget] = None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        img_rect = QRectF(0.0, 0.0, self._w, self._h)
        painter.drawPixmap(img_rect, self._pixmap, QRectF(0.0, 0.0, self._w, self._h))

        u = self._inv_local_px()
        if not self.isSelected():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 22), 1.0 * u))
            painter.drawRect(img_rect)
            return

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 120), 2.2 * u))
        painter.drawRect(img_rect)
        painter.setPen(QPen(QColor("#F8FAFC"), 1.3 * u))
        painter.drawRect(img_rect)

        handles = self._handle_rects_local()
        rot_center = handles["rotate"].center()
        painter.setPen(QPen(QColor(248, 250, 252, 200), 1.2 * u))
        painter.drawLine(QPointF(self._w * 0.5, 0.0), rot_center)

        painter.setPen(QPen(QColor("#0F1117"), 1.2 * u))
        painter.setBrush(QColor("#FFFFFF"))
        for name, rect in handles.items():
            if name == "rotate":
                painter.drawEllipse(rect)
            else:
                painter.drawPath(smooth_rect(rect, 2.0 * u))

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
        if hit in ("scale_tl", "scale_br", "scale_tr", "scale_bl"):
            # 考虑图元旋转 90° 奇数次与单轴镜像，使对角缩放光标始终与视觉对角线一致
            base_fdiag = hit in ("scale_tl", "scale_br")
            rot_odd = (int(round(self._rot / 90.0)) % 2) == 1
            flipped = self._flip_x ^ self._flip_y
            use_fdiag = base_fdiag ^ rot_odd ^ flipped
            self.setCursor(Qt.CursorShape.SizeFDiagCursor if use_fdiag else Qt.CursorShape.SizeBDiagCursor)
        elif hit == "rotate":
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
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
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._handle_mode:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                self._handle_mode = ""
                self.setCursor(Qt.CursorShape.OpenHandCursor)
                event.accept()
                return
            cur = event.scenePos()
            dx = cur.x() - self._drag_start_center_scene.x()
            dy = cur.y() - self._drag_start_center_scene.y()
            if self._handle_mode.startswith("scale_"):
                dist = max(4.0, math.hypot(dx, dy))
                ratio = dist / self._drag_start_dist
                self.prepareGeometryChange()
                self._scale = max(MIN_ITEM_SCALE, min(MAX_ITEM_SCALE, self._drag_start_scale * ratio))
                self._apply_transform()
                self.update()
            elif self._handle_mode == "rotate":
                angle = math.degrees(math.atan2(dy, dx))
                new_rot = (self._drag_start_rot + (angle - self._drag_start_angle)) % 360.0
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    new_rot = round(new_rot / 15.0) * 15.0
                self.prepareGeometryChange()
                self._rot = new_rot % 360.0
                self._apply_transform()
                self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._handle_mode:
            self._handle_mode = ""
            self.changed.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if (self.pos() - self._move_origin).manhattanLength() > 0.5:
                self.changed.emit()


class RefBoardView(QGraphicsView):
    """无限画布视图：FullViewportUpdate 零残影、左键拖空白平移、右键拖移窗、Shift+左键自绘框选。"""

    files_dropped = pyqtSignal(list, QPointF)
    image_dropped = pyqtSignal(QPixmap, QPointF)
    image_bytes_dropped = pyqtSignal(bytes, QPointF)
    web_image_dropped = pyqtSignal(list, str, QPointF)
    qref_dropped = pyqtSignal(str)
    drop_unsupported = pyqtSignal(str)
    zoom_changed = pyqtSignal(float)
    view_changed = pyqtSignal()
    ctrl_wheel_scale = pyqtSignal(float)
    double_clicked = pyqtSignal(object)
    context_requested = pyqtSignal(QPoint, object)
    window_drag_delta = pyqtSignal(QPoint)
    window_drag_finished = pyqtSignal()

    def __init__(self, scene: QGraphicsScene, *, is_light: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(scene, parent)
        self._is_light = bool(is_light)

        # 左键/中键/空格平移画布状态
        self._panning = False
        self._pan_btn = Qt.MouseButton.NoButton
        self._pan_start = QPoint()
        self._pan_moved = False
        self._space_held = False

        # 右键拖动整个画板窗口状态（原地右键仍弹菜单）
        self._win_dragging = False
        self._win_drag_start_global = QPoint()
        self._win_drag_last_global = QPoint()
        self._win_drag_moved = False

        # Shift+左键自定义无残影框选状态
        self._box_selecting = False
        self._box_start_vp = QPoint()
        self._box_cur_vp = QPoint()
        self._box_press_item: Optional[object] = None

        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        # 整页重绘彻底杜绝 Windows Qt5 局部脏区残留条纹与手柄残线
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # 禁用 Qt 原生 RubberBandDrag（其在透明/点阵背景上会产生严重蓝灰条纹 Bug）
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setStyleSheet("QGraphicsView { background: transparent; border: none; }")

    def _raw_zoom(self) -> float:
        t = self.transform()
        return max(1e-6, math.hypot(t.m11(), t.m12()))

    @property
    def zoom_factor(self) -> float:
        return max(MIN_ZOOM, min(MAX_ZOOM, self._raw_zoom()))

    @property
    def is_box_selecting(self) -> bool:
        return self._box_selecting

    def selection_box_viewport_rect(self) -> QRectF:
        if not self._box_selecting:
            return QRectF()
        return QRectF(QPointF(self._box_start_vp), QPointF(self._box_cur_vp)).normalized()

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self.viewport().update()

    def clamp_view_zoom(self) -> None:
        """在 fitInView 之后将真实变换矩阵钳回 [MIN_ZOOM, MAX_ZOOM]，避免越界导致后续缩放失真。"""
        raw = self._raw_zoom()
        clamped = max(MIN_ZOOM, min(MAX_ZOOM, raw))
        if abs(clamped - raw) > 1e-5:
            center = self.mapToScene(self.viewport().rect().center())
            factor = clamped / raw
            self.scale(factor, factor)
            self.centerOn(center)

    def set_zoom(self, zoom: float, *, emit_signal: bool = True) -> None:
        z = max(MIN_ZOOM, min(MAX_ZOOM, float(zoom)))
        cur = self._raw_zoom()
        if abs(z - cur) < 1e-4:
            return
        factor = z / cur
        self.scale(factor, factor)
        if emit_signal:
            self.zoom_changed.emit(self.zoom_factor)

    def cancel_active_interactions(self) -> None:
        """统一清空所有进行中的鼠标/空格/框选/图元手柄状态，防止切窗或失焦后卡死。"""
        need_redraw = self._box_selecting
        self._space_held = False
        self._panning = False
        self._pan_btn = Qt.MouseButton.NoButton
        self._pan_moved = False
        self._win_dragging = False
        self._win_drag_moved = False
        self._box_selecting = False
        self._box_press_item = None
        if self.scene() is not None:
            for it in self.scene().items():
                if isinstance(it, RefPixmapItem):
                    it.cancel_interaction()
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        if need_redraw:
            self.viewport().update()

    def focusOutEvent(self, event) -> None:
        self.cancel_active_interactions()
        super().focusOutEvent(event)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        bg = QColor("#F3F5F9") if self._is_light else QColor("#12141A")
        painter.fillRect(rect, bg)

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
        steps = float(delta) / 120.0
        factor = 1.12 ** steps
        if (event.modifiers() & Qt.KeyboardModifier.ControlModifier) and any(
            isinstance(it, RefPixmapItem) for it in self.scene().selectedItems()
        ):
            self.ctrl_wheel_scale.emit(factor)
            event.accept()
            return
        cur = self._raw_zoom()
        target = max(MIN_ZOOM, min(MAX_ZOOM, cur * factor))
        actual = target / cur
        if abs(actual - 1.0) > 1e-4:
            self.scale(actual, actual)
            self.zoom_changed.emit(self.zoom_factor)
            self.view_changed.emit()
        event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hit_item = self.itemAt(event.position().toPoint())
            self.double_clicked.emit(hit_item)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if event.key() in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
            Qt.Key.Key_PageUp,
            Qt.Key.Key_PageDown,
        ):
            # 阻止 QAbstractScrollArea 消费方向键/翻页键滚动隐藏滚动条，冒泡交由 RefBoardWindow 处理
            event.ignore()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            if not self._panning:
                self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def _apply_box_selection(self, vp_rect: QRectF) -> None:
        if vp_rect.width() < 3.0 and vp_rect.height() < 3.0:
            return
        scene_poly = self.mapToScene(vp_rect.toRect())
        scene_rect = scene_poly.boundingRect()
        for it in self.scene().items():
            if isinstance(it, RefPixmapItem) and it.image_scene_rect().intersects(scene_rect):
                it.setSelected(True)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        # 1. 中键或空格+左键：直接平移画布
        if event.button() == Qt.MouseButton.MiddleButton or (event.button() == Qt.MouseButton.LeftButton and self._space_held):
            self._panning = True
            self._pan_btn = event.button()
            self._pan_start = pos
            self._pan_moved = True
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        # 2. 右键：拖动移整个画板窗口；原地轻点弹紧凑菜单
        if event.button() == Qt.MouseButton.RightButton:
            gpos = event.globalPosition().toPoint()
            self._win_dragging = True
            self._win_drag_start_global = gpos
            self._win_drag_last_global = gpos
            self._win_drag_moved = False
            event.accept()
            return

        # 3. 左键：Shift+左键自绘框选多图（轻点图片则加选/减选）；点在空白处拖动画布（轻点取消选中）；点在图片上照常移图/缩放/旋转
        if event.button() == Qt.MouseButton.LeftButton:
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self._box_selecting = True
                self._box_start_vp = pos
                self._box_cur_vp = pos
                self._box_press_item = self.itemAt(pos)
                self.viewport().setCursor(Qt.CursorShape.CrossCursor)
                self.viewport().update()
                event.accept()
                return

            hit_item = self.itemAt(pos)
            if hit_item is None:
                self._panning = True
                self._pan_btn = Qt.MouseButton.LeftButton
                self._pan_start = pos
                self._pan_moved = False
                event.accept()
                return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        if self._box_selecting:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                self._box_selecting = False
                self._box_press_item = None
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space_held else Qt.CursorShape.ArrowCursor)
                self.viewport().update()
                event.accept()
                return
            self._box_cur_vp = pos
            self.viewport().update()
            event.accept()
            return

        if self._win_dragging:
            if not (event.buttons() & Qt.MouseButton.RightButton):
                moved = self._win_drag_moved
                self._win_dragging = False
                self._win_drag_moved = False
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space_held else Qt.CursorShape.ArrowCursor)
                if moved:
                    self.window_drag_finished.emit()
                event.accept()
                return
            now = event.globalPosition().toPoint()
            if not self._win_drag_moved and (now - self._win_drag_start_global).manhattanLength() > 4:
                self._win_drag_moved = True
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._win_drag_moved:
                delta = now - self._win_drag_last_global
                self._win_drag_last_global = now
                if not delta.isNull():
                    self.window_drag_delta.emit(delta)
            event.accept()
            return

        if self._panning:
            if not (event.buttons() & self._pan_btn):
                moved = self._pan_moved
                self._panning = False
                self._pan_btn = Qt.MouseButton.NoButton
                self._pan_moved = False
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space_held else Qt.CursorShape.ArrowCursor)
                if moved:
                    self.view_changed.emit()
                event.accept()
                return
            delta = pos - self._pan_start
            if not self._pan_moved and delta.manhattanLength() > 3:
                self._pan_moved = True
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._pan_moved:
                self._pan_start = pos
                self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        if self._box_selecting and event.button() == Qt.MouseButton.LeftButton:
            self._box_cur_vp = pos
            box = self.selection_box_viewport_rect()
            press_item = self._box_press_item
            self._box_selecting = False
            self._box_press_item = None
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space_held else Qt.CursorShape.ArrowCursor)
            if box.width() < 3.0 and box.height() < 3.0:
                hit_item = self.itemAt(pos)
                target = hit_item if isinstance(hit_item, RefPixmapItem) else (
                    press_item if isinstance(press_item, RefPixmapItem) else None
                )
                if target is not None:
                    target.setSelected(not target.isSelected())
            else:
                self._apply_box_selection(box)
            self.viewport().update()
            event.accept()
            return

        if self._win_dragging and event.button() == Qt.MouseButton.RightButton:
            moved = self._win_drag_moved
            self._win_dragging = False
            self._win_drag_moved = False
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space_held else Qt.CursorShape.ArrowCursor)
            if moved:
                self.window_drag_finished.emit()
            else:
                hit_item = self.itemAt(pos)
                self.context_requested.emit(event.globalPosition().toPoint(), hit_item)
            event.accept()
            return

        if self._panning and event.button() == self._pan_btn:
            was_left = self._pan_btn == Qt.MouseButton.LeftButton
            moved = self._pan_moved
            self._panning = False
            self._pan_btn = Qt.MouseButton.NoButton
            self._pan_moved = False
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space_held else Qt.CursorShape.ArrowCursor)
            if was_left and not moved:
                self.scene().clearSelection()
            elif moved:
                self.view_changed.emit()
            event.accept()
            return

        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        event.accept()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        md = event.mimeData()
        if md is not None and (md.hasUrls() or md.hasImage() or md.hasHtml()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        md = event.mimeData()
        if md is None:
            return
        scene_pos = self.mapToScene(event.position().toPoint())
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
        if md.hasImage():
            raw_img = md.imageData()
            pix: Optional[QPixmap] = None
            if isinstance(raw_img, QPixmap) and not raw_img.isNull():
                pix = QPixmap(raw_img)
            elif isinstance(raw_img, QImage) and not raw_img.isNull():
                pix = QPixmap.fromImage(raw_img)
            if pix is not None and not pix.isNull():
                self.image_dropped.emit(pix, scene_pos)
                event.acceptProposedAction()
                return
        # 浏览器网页图片拖拽：从 HTML <img> / srcset / 远程 URL 中提取真实图片地址并自动抓取
        remote_urls = [u.toString() for u in (md.urls() if md.hasUrls() else []) if not u.isLocalFile()]
        html_str = md.html() if md.hasHtml() else ""
        text_str = md.text() if md.hasText() else ""
        candidates, referer = extract_dropped_web_image_candidates(html_str, remote_urls, text_str)
        if candidates:
            # 若首位就是 data:image base64 内联图，立即本地解码无需联网
            if candidates[0].lower().startswith("data:image/"):
                raw = decode_data_image_url(candidates[0])
                if raw and _is_valid_image_bytes(raw):
                    self.image_bytes_dropped.emit(raw, scene_pos)
                    event.acceptProposedAction()
                    return
            self.web_image_dropped.emit(candidates, referer, scene_pos)
            event.acceptProposedAction()
            return
        if md.hasUrls() or md.hasHtml():
            self.drop_unsupported.emit("unsupported_file")
            event.acceptProposedAction()
            return
        super().dropEvent(event)


class _FloatingBoardDock(QWidget):
    """极简自动隐藏悬浮胶囊工具条（严格 2:1 留白、主界面同款激活图钉、即时名称+快捷键提示）。"""

    action_triggered = pyqtSignal(str)
    drag_delta = pyqtSignal(QPoint)
    drag_finished = pyqtSignal()
    hover_state_changed = pyqtSignal(bool)

    _BTN_KEYS: Tuple[str, ...] = ("import", "capture", "pack", "fit", "save", "pin", "close")
    _BTN_SHORTCUTS: Dict[str, str] = {
        "import": "",
        "capture": "",
        "pack": "G",
        "fit": "F",
        "save": "Ctrl+S",
        "pin": "P",
        "close": "Esc",
    }

    def __init__(self, *, lang: str = "zh", is_light: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._lang = "en" if lang == "en" else "zh"
        self._is_light = bool(is_light)
        self._title = ""
        self._count = 0
        self._pinned = True
        self._hover_key = ""
        self._pressed_key = ""
        self._dragging = False
        self._drag_last_global = QPoint()
        self._btn_rects: List[Tuple[str, QRectF]] = []
        self._tip: Optional[InstantHoverTip] = None

        # 顺滑微动效状态（零外部依赖，静止自动停表零 CPU 占用）
        self._pill_rect = QRectF()
        self._pill_opacity = 0.0
        self._pill_danger = 0.0
        self._reveal_alpha = 1.0
        self._btn_scales: Dict[str, float] = {k: 1.0 for k in self._BTN_KEYS}
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._step_anim)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self._ensure_tip()
        self._recompute_layout()

    def _start_anim(self) -> None:
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def _step_anim(self) -> None:
        # 指数阻尼插值（约 130ms 到位，中途可随时打断反向衔接）
        k_fast = 0.32
        k_med = 0.26
        active = False

        if self._reveal_alpha < 0.995:
            self._reveal_alpha += (1.0 - self._reveal_alpha) * 0.28
            if self._reveal_alpha > 0.995:
                self._reveal_alpha = 1.0
            else:
                active = True

        target_rect = self.button_rect_for(self._hover_key) if self._hover_key else None
        target_op = 1.0 if target_rect is not None else 0.0
        target_danger = 1.0 if self._hover_key == "close" else 0.0

        if target_rect is not None:
            if self._pill_rect.isNull() or self._pill_opacity < 0.04:
                self._pill_rect = QRectF(target_rect)
            else:
                nx = self._pill_rect.x() + (target_rect.x() - self._pill_rect.x()) * k_fast
                ny = self._pill_rect.y() + (target_rect.y() - self._pill_rect.y()) * k_fast
                nw = self._pill_rect.width() + (target_rect.width() - self._pill_rect.width()) * k_fast
                nh = self._pill_rect.height() + (target_rect.height() - self._pill_rect.height()) * k_fast
                if (
                    abs(nx - target_rect.x()) > 0.2
                    or abs(ny - target_rect.y()) > 0.2
                    or abs(nw - target_rect.width()) > 0.2
                ):
                    self._pill_rect = QRectF(nx, ny, nw, nh)
                    active = True
                else:
                    self._pill_rect = QRectF(target_rect)

        if abs(self._pill_opacity - target_op) > 0.01:
            self._pill_opacity += (target_op - self._pill_opacity) * k_med
            active = True
        else:
            self._pill_opacity = target_op

        if abs(self._pill_danger - target_danger) > 0.01:
            self._pill_danger += (target_danger - self._pill_danger) * k_med
            active = True
        else:
            self._pill_danger = target_danger

        for key in self._BTN_KEYS:
            if key == self._pressed_key:
                t_sc = 0.96
            elif key == self._hover_key:
                t_sc = 1.02
            else:
                t_sc = 1.0
            cur = self._btn_scales.get(key, 1.0)
            if abs(cur - t_sc) > 0.004:
                self._btn_scales[key] = cur + (t_sc - cur) * k_fast
                active = True
            else:
                self._btn_scales[key] = t_sc

        self.update()
        if not active:
            self._anim_timer.stop()

    def _ensure_tip(self) -> InstantHoverTip:
        if self._tip is None:
            tip = InstantHoverTip(is_light=self._is_light)
            # 绑定 C++ 级 destroyed 信号，即使未经过 closeEvent 直接 deleteLater 也不泄漏顶层提示窗
            self.destroyed.connect(tip.close)
            self.destroyed.connect(tip.deleteLater)
            self._tip = tip
        return self._tip

    @property
    def tip_widget(self) -> InstantHoverTip:
        return self._ensure_tip()

    def dispose_tooltip(self) -> None:
        """销毁独立的顶层 InstantHoverTip 窗口，避免画板关闭后顶层控件泄漏。"""
        tip = self._tip
        self._tip = None
        if tip is not None:
            try:
                tip.hide_tip()
                tip.close()
                tip.deleteLater()
            except RuntimeError:
                pass

    def cancel_interaction(self) -> None:
        """在隐藏或失焦时中断未完成的胶囊拖窗状态。"""
        if self._dragging:
            self._dragging = False
        self._hover_key = ""
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.hide_tooltip()

    def button_rect_for(self, key: str) -> Optional[QRectF]:
        for k, r in self._btn_rects:
            if k == key:
                return QRectF(r)
        return None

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
            if self._tip is not None:
                self._tip.set_theme(self._is_light)
        self._recompute_layout()
        self.update()

    def _badge_text(self) -> str:
        from i18n import t

        return t("board_count_badge", self._lang, count=self._count)

    def _tip_info_for(self, key: str) -> Tuple[str, str]:
        from i18n import t

        label_keys = {
            "import": "board_add_images",
            "capture": "board_capture_to_board",
            "pack": "board_pack_grid",
            "fit": "board_fit_view",
            "save": "board_save_file",
            "pin": "board_always_on_top",
            "close": "board_close",
        }
        lk = label_keys.get(key)
        if not lk:
            return "", ""
        return t(lk, self._lang), self._BTN_SHORTCUTS.get(key, "")

    def _recompute_layout(self) -> None:
        # Apple 同心圆角几何：外胶囊 r=12，上下 pad_y=4 -> 内部按钮 r=8；三组逻辑分组（整理 | 窗口 | 关闭）
        outer_pad = 2.0
        pad_x = 10.0
        pad_y = 4.0
        bw, bh = 28.0, 28.0
        gap = 4.0
        sep_w = 13.0
        grip_w = 12.0

        bf = QFont("Microsoft YaHei UI", 8)
        bf.setWeight(QFont.Weight.Medium)
        fm_b = QFontMetrics(bf)
        badge_w = float(fm_b.horizontalAdvance(self._badge_text())) + 12.0

        # 左侧：拖拽点阵(12) + 间距(6) + 张数胶囊 + 分隔线(13) + 7 按钮（save 与 close 前各有分组分隔线）
        x = outer_pad + pad_x + grip_w + 6.0 + badge_w + sep_w
        y = outer_pad + pad_y
        rects: List[Tuple[str, QRectF]] = []
        for idx, k in enumerate(self._BTN_KEYS):
            if k in ("save", "close"):
                x += sep_w - gap
            rects.append((k, QRectF(x, y, bw, bh)))
            x += bw + (gap if idx < len(self._BTN_KEYS) - 1 else 0.0)

        total_w = int(math.ceil(x + pad_x + outer_pad))
        total_h = int(math.ceil(bh + pad_y * 2.0 + outer_pad * 2.0))
        self._btn_rects = rects
        self.setFixedSize(total_w, total_h)

    def _hit_btn(self, pos: QPoint) -> str:
        pt = QPointF(pos)
        for k, r in self._btn_rects:
            if r.contains(pt):
                return k
        return ""

    def hide_tooltip(self) -> None:
        if self._tip is not None:
            try:
                self._tip.hide_tip()
            except RuntimeError:
                self._tip = None

    def show_tooltip_for(self, key: str, *, instant: bool = True) -> None:
        """手动展示指定按钮的即时提示（供交互与桌面视觉验收脚本共用）。"""
        rect = self.button_rect_for(key)
        if rect is None:
            self.hide_tooltip()
            return
        label, shortcut = self._tip_info_for(key)
        if not label:
            self.hide_tooltip()
            return
        tl = self.mapToGlobal(rect.topLeft().toPoint())
        global_rect = QRect(tl, rect.size().toSize())
        self._hover_key = key
        self.update()
        self._ensure_tip().request_show(global_rect, label, shortcut, instant=instant)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._reveal_alpha < 0.995:
            p.setOpacity(max(0.0, min(1.0, self._reveal_alpha)))
            p.translate(0.0, (1.0 - self._reveal_alpha) * -4.5)
        body = QRectF(2.0, 2.0, self.width() - 4.0, self.height() - 4.0)

        if self._is_light:
            shadow = QColor(15, 23, 42, 28)
            bg = QColor(253, 254, 255, 244)
            border = QColor(15, 23, 42, 32)
            line = QColor(15, 23, 42, 24)
            grip_col = QColor(15, 23, 42, 66)
            fg_main = QColor("#111827")
            fg_muted = QColor("#526075")
            pill_bg = QColor(15, 23, 42, 11)
            hover_bg = QColor(15, 23, 42, 18)
            pin_bg = QColor(2, 132, 199, 28)
            pin_bd = QColor(2, 132, 199, 82)
            pin_fg = QColor("#0369A1")
            top_hi = QColor(255, 255, 255, 224)
        else:
            shadow = QColor(0, 0, 0, 102)
            bg = QColor(18, 21, 28, 236)
            border = QColor(255, 255, 255, 34)
            line = QColor(255, 255, 255, 24)
            grip_col = QColor(255, 255, 255, 72)
            fg_main = QColor("#F1F4F9")
            fg_muted = QColor("#9AA4B8")
            pill_bg = QColor(255, 255, 255, 14)
            hover_bg = QColor(255, 255, 255, 24)
            pin_bg = QColor(56, 189, 248, 38)
            pin_bd = QColor(125, 211, 252, 92)
            pin_fg = QColor("#7DD3FC")
            top_hi = QColor(255, 255, 255, 30)

        # 轻微悬浮投影 + 精密同心液态玻璃胶囊本体（外 r=12，内按钮 r=8）
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shadow)
        p.drawPath(smooth_rect(body.adjusted(0.0, 1.2, 0.0, 2.0), 12.5))

        p.setBrush(bg)
        p.setPen(QPen(border, 1.0))
        p.drawPath(smooth_rect(body, 12.0))

        # 顶部 1px 玻璃高光发丝线
        p.setPen(QPen(top_hi, 1.0))
        p.drawLine(QPointF(body.left() + 12.0, body.top() + 1.0), QPointF(body.right() - 12.0, body.top() + 1.0))

        # 左侧 3×2 精致微点拖拽把手
        gx0 = body.left() + 11.5
        gy_mid = body.center().y()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grip_col)
        for col in range(2):
            for row in (-1, 0, 1):
                p.drawEllipse(QPointF(gx0 + col * 4.0, gy_mid + row * 3.8), 1.05, 1.05)

        # 紧凑张数微胶囊（高对比易读 + 同心圆角 r=6）
        badge_text = self._badge_text()
        bf = QFont("Microsoft YaHei UI", 8)
        bf.setWeight(QFont.Weight.Medium)
        p.setFont(bf)
        fm_b = QFontMetrics(bf)
        bw = float(fm_b.horizontalAdvance(badge_text)) + 12.0
        bh = float(fm_b.height()) + 6.0
        badge_r = QRectF(body.left() + 28.0, body.center().y() - bh * 0.5, bw, bh)
        p.setBrush(pill_bg)
        p.drawPath(smooth_rect(badge_r, nested_radius(12.5, badge_r.top() - body.top() + 0.5)))
        p.setPen(fg_muted)
        p.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, badge_text)

        # 张数与第一组按钮间分隔线
        if self._btn_rects:
            sep1_x = self._btn_rects[0][1].left() - 6.5
            p.setPen(QPen(line, 1.0))
            p.drawLine(QPointF(sep1_x, body.top() + 8.5), QPointF(sep1_x, body.bottom() - 8.5))

        icon_map = {
            "import": "open",
            "capture": "crop",
            "pack": "grid",
            "fit": "fit",
            "save": "save",
            "pin": "pin",
            "close": "close",
        }

        btn_r = nested_radius(12.5, self._btn_rects[0][1].top() - body.top() + 0.5)
        # 先画置顶强调底板与三组间分隔线（save 前、close 前隔离防误触）
        for key, rect in self._btn_rects:
            if key in ("save", "close"):
                sep_x = rect.left() - 6.5
                p.setPen(QPen(line, 1.0))
                p.drawLine(QPointF(sep_x, body.top() + 8.5), QPointF(sep_x, body.bottom() - 8.5))
            if key == "pin" and self._pinned:
                p.setBrush(pin_bg)
                p.setPen(QPen(pin_bd, 0.95))
                p.drawPath(smooth_rect(rect.adjusted(0.475, 0.475, -0.475, -0.475), btn_r - 0.475))

        # 唯一连续滑动悬停高亮胶囊（仅照亮当前这一颗按键，在 7 键间顺滑滑行）
        eff_pill_op = self._pill_opacity
        eff_pill_rect = self._pill_rect
        eff_danger = self._pill_danger
        if self._hover_key and eff_pill_op < 0.02 and not self._anim_timer.isActive():
            tr = self.button_rect_for(self._hover_key)
            if tr is not None:
                eff_pill_rect = tr
                eff_pill_op = 1.0
                eff_danger = 1.0 if self._hover_key == "close" else 0.0

        if eff_pill_op > 0.01 and not eff_pill_rect.isNull():
            d = max(0.0, min(1.0, eff_danger))
            danger_col = QColor(220, 38, 38, 224) if self._is_light else QColor(239, 68, 68, 212)
            r_col = round(hover_bg.red() + (danger_col.red() - hover_bg.red()) * d)
            g_col = round(hover_bg.green() + (danger_col.green() - hover_bg.green()) * d)
            b_col = round(hover_bg.blue() + (danger_col.blue() - hover_bg.blue()) * d)
            a_col = round((hover_bg.alpha() + (danger_col.alpha() - hover_bg.alpha()) * d) * eff_pill_op)
            p.setBrush(QColor(r_col, g_col, b_col, a_col))
            if d < 0.5:
                bd_a = round((34 if self._is_light else 42) * eff_pill_op * (1.0 - d))
                p.setPen(QPen(QColor(15, 23, 42, bd_a) if self._is_light else QColor(255, 255, 255, bd_a), 0.85))
            else:
                p.setPen(Qt.PenStyle.NoPen)
            inset = 0.425 if d < 0.5 else 0.0
            p.drawPath(smooth_rect(eff_pill_rect.adjusted(inset, inset, -inset, -inset), btn_r - inset))

        for key, rect in self._btn_rects:
            hovered = key == self._hover_key
            if key == "pin" and self._pinned:
                ic = pin_fg
            elif key == "close" and hovered:
                ic = QColor("#FFFFFF")
            else:
                ic = fg_main if hovered else fg_muted

            sc = self._btn_scales.get(key, 1.0)
            p.save()
            if abs(sc - 1.0) > 0.002:
                cx, cy = rect.center().x(), rect.center().y()
                p.translate(cx, cy)
                p.scale(sc, sc)
                p.translate(-cx, -cy)
            ir = QRectF(rect.center().x() - 7.0, rect.center().y() - 7.0, 14.0, 14.0)
            _draw_board_dock_icon(p, icon_map[key], ir, ic)
            p.restore()

    def showEvent(self, event) -> None:
        self._reveal_alpha = 0.0
        self._start_anim()
        super().showEvent(event)

    def enterEvent(self, event) -> None:
        self.hover_state_changed.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_key = ""
        self._pressed_key = ""
        self.hide_tooltip()
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._start_anim()
        self.hover_state_changed.emit(False)
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._dragging = False
        self._hover_key = ""
        self._pressed_key = ""
        self._pill_opacity = 0.0
        self._anim_timer.stop()
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.hide_tooltip()
        super().hideEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_btn(event.position().toPoint())
            if hit:
                self._pressed_key = hit
                self._btn_scales[hit] = 0.96
                self._start_anim()
                self.hide_tooltip()
                self.action_triggered.emit(hit)
                event.accept()
                return
            self._dragging = True
            self._drag_last_global = event.globalPosition().toPoint()
            self.hide_tooltip()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                self._dragging = False
                self.setCursor(Qt.CursorShape.ArrowCursor)
                self.drag_finished.emit()
                event.accept()
                return
            now = event.globalPosition().toPoint()
            delta = now - self._drag_last_global
            self._drag_last_global = now
            if not delta.isNull():
                self.drag_delta.emit(delta)
            event.accept()
            return

        hit = self._hit_btn(event.position().toPoint())
        changed = hit != self._hover_key
        if changed:
            self._hover_key = hit
            self._start_anim()
        if hit:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if changed:
                rect = self.button_rect_for(hit)
                label, shortcut = self._tip_info_for(hit)
                if rect is not None and label:
                    tl = self.mapToGlobal(rect.topLeft().toPoint())
                    self._ensure_tip().request_show(QRect(tl, rect.size().toSize()), label, shortcut, instant=False)
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.hide_tooltip()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._pressed_key:
            self._pressed_key = ""
            self._start_anim()
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.drag_finished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class RefBoardWindow(QWidget):
    """PureRef 风格无限参考图画板主窗口（全画布沉浸 + 自动隐藏悬浮胶囊 + 1/4 屏默认大小）。"""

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
        self._autosave_dirty = False
        self._file_dirty = False
        self._autosave_loaded = False
        self._active_menu: Optional[CompactContextMenu] = None

        # 30 步撤销/重做历史栈（含图元、字节、选区、工程文件关联）、Pixmap 缓存与双击聚焦视角记忆
        self._undo_stack: List[Tuple[List[RefImageItem], Dict[str, bytes], Tuple[str, ...], Optional[Path]]] = []
        self._redo_stack: List[Tuple[List[RefImageItem], Dict[str, bytes], Tuple[str, ...], Optional[Path]]] = []
        self._history_baseline: Tuple[List[RefImageItem], Dict[str, bytes], Tuple[str, ...], Optional[Path]] = (
            [],
            {},
            (),
            None,
        )
        self._pixmap_cache: Dict[str, QPixmap] = {}
        self._history_suspend = False
        self._last_coalesce_kind: str = ""
        self._last_coalesce_at = 0.0
        self._last_coalesce_ids: Tuple[str, ...] = ()
        self._focused_item_id: str = ""
        self._focus_prev_view: Optional[Tuple[QTransform, QPointF]] = None
        self._board_generation = 0
        self._web_fetch_workers: List[_WebImageFetchWorker] = []
        self._closing = False

        # 自动隐藏悬浮工具条状态：空画板常显；有图后默认自动隐藏，顶边悬停唤出，Tab 可手动固定
        self._dock_pinned = False
        self._dock_hovered = False
        self._top_hotzone_active = False
        self._dock_hide_timer = QTimer(self)
        self._dock_hide_timer.setSingleShot(True)
        self._dock_hide_timer.setInterval(DOCK_AUTO_HIDE_MS)
        self._dock_hide_timer.timeout.connect(self._collapse_dock_if_auto)

        # 非阻塞四边/角落缩放状态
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
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(MIN_BOARD_W, MIN_BOARD_H)
        self.setGeometry(compute_quarter_screen_rect())
        self.setMouseTracking(True)

        self.scene = QGraphicsScene(QRectF(-50000, -50000, 100000, 100000), self)
        self.view = RefBoardView(self.scene, is_light=self._is_light, parent=self)
        self.view.files_dropped.connect(self._on_files_dropped)
        self.view.image_dropped.connect(self._on_image_dropped)
        self.view.image_bytes_dropped.connect(self._on_image_bytes_dropped)
        self.view.web_image_dropped.connect(self._on_web_image_dropped)
        self.view.qref_dropped.connect(lambda p: self.open_qref_file(Path(p)))
        self.view.drop_unsupported.connect(self._on_drop_unsupported)
        self.view.zoom_changed.connect(lambda z: self._show_toast(f"{int(round(z * 100))}%", 900))
        self.view.view_changed.connect(self._mark_view_dirty)
        self.view.ctrl_wheel_scale.connect(self._on_ctrl_wheel_scale)
        self.view.double_clicked.connect(self._on_canvas_double_clicked)
        self.view.context_requested.connect(self._open_context_menu)
        self.view.window_drag_delta.connect(lambda d: self.move(self.pos() + d))
        self.view.window_drag_finished.connect(self._mark_dirty)
        # 在 viewport 上安装事件过滤器：同时支撑 100% 满屏画布下的四边缩放与顶部热区自动唤出
        self.view.viewport().installEventFilter(self)

        # 100% 满屏沉浸画布（四周仅留 1px 极细发丝描边）
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.view, 1)

        # 悬浮胶囊工具条（直接浮在画布上方，完全不占固定行高）
        self.dock = _FloatingBoardDock(lang=self._lang, is_light=self._is_light, parent=self)
        self.header = self.dock  # 向后兼容别名
        self.dock.action_triggered.connect(self._on_dock_action)
        self.dock.drag_delta.connect(lambda d: self.move(self.pos() + d))
        self.dock.drag_finished.connect(self._mark_dirty)
        self.dock.hover_state_changed.connect(self._on_dock_hover_changed)
        self.dock.raise_()

        self._sync_dock()
        self._reposition_dock()
        self._update_dock_visibility(immediate=True)

    @property
    def _dirty(self) -> bool:
        return self._autosave_dirty

    @_dirty.setter
    def _dirty(self, value: bool) -> None:
        self._autosave_dirty = bool(value)

    @property
    def item_count(self) -> int:
        return len(self.all_image_items())

    @property
    def always_on_top(self) -> bool:
        return self._always_on_top

    @property
    def board_opacity(self) -> float:
        return self._opacity

    @property
    def dock_pinned(self) -> bool:
        return self._dock_pinned

    @property
    def dock_visible(self) -> bool:
        return self.dock.isVisible()

    def all_image_items(self) -> List[RefPixmapItem]:
        items = [it for it in self.scene.items() if isinstance(it, RefPixmapItem)]
        items.sort(key=lambda x: x.zValue())
        return items

    def selected_image_items(self) -> List[RefPixmapItem]:
        items = [it for it in self.scene.selectedItems() if isinstance(it, RefPixmapItem)]
        items.sort(key=lambda x: x.zValue())
        return items

    def reset_to_quarter_screen(self) -> None:
        """强制重置窗口为当前屏幕可用区域的精确 1/4 大小并居中。"""
        self.setGeometry(compute_quarter_screen_rect())
        self._reposition_dock()
        self._mark_dirty()

    def set_dock_pinned(self, pinned: bool, *, show_toast: bool = True) -> None:
        self._dock_pinned = bool(pinned)
        self._update_dock_visibility(immediate=True)
        if show_toast:
            from i18n import t

            self._show_toast(t("board_dock_pinned" if self._dock_pinned else "board_dock_auto", self._lang), 1000)

    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "zh"
        self._sync_dock()
        self._reposition_dock()
        self.view.viewport().update()

    def set_theme(self, is_light: bool) -> None:
        self._is_light = bool(is_light)
        self.view.set_theme(self._is_light)
        self.dock.set_state(is_light=self._is_light)
        self.update()

    def _sync_dock(self) -> None:
        title = self._current_file.stem if self._current_file is not None else ""
        self.dock.set_state(
            title=title,
            count=self.item_count,
            pinned=self._always_on_top,
            lang=self._lang,
            is_light=self._is_light,
        )
        self._reposition_dock()

    def _reposition_dock(self) -> None:
        dw = self.dock.width()
        x = max(8, (self.width() - dw) // 2)
        self.dock.move(x, DOCK_TOP_MARGIN)
        self.dock.raise_()

    def _should_show_dock(self) -> bool:
        return self.item_count == 0 or self._dock_pinned or self._dock_hovered or self._top_hotzone_active

    def _update_dock_visibility(self, *, immediate: bool = False) -> None:
        if self._should_show_dock():
            self._dock_hide_timer.stop()
            self._reposition_dock()
            if not self.dock.isVisible():
                self.dock.show()
                self.dock.raise_()
                self.view.viewport().update()
            return
        if immediate:
            self._dock_hide_timer.stop()
            self.dock.hide_tooltip()
            if self.dock.isVisible():
                self.dock.hide()
                self.view.viewport().update()
        else:
            if self.dock.isVisible() and not self._dock_hide_timer.isActive():
                self._dock_hide_timer.start()

    def _collapse_dock_if_auto(self) -> None:
        if not self._should_show_dock():
            self.dock.hide_tooltip()
            if self.dock.isVisible():
                self.dock.hide()
                self.view.viewport().update()

    def _on_dock_hover_changed(self, hovered: bool) -> None:
        self._dock_hovered = bool(hovered)
        self._update_dock_visibility(immediate=False)

    def _show_toast(self, text: str, duration_ms: int = 1200) -> None:
        self._toast_text = text
        self._toast_timer.start(duration_ms)
        self.view.viewport().update()

    def _clear_toast(self) -> None:
        self._toast_text = ""
        self.view.viewport().update()

    def _clear_focus_state(self) -> None:
        self._focused_item_id = ""
        self._focus_prev_view = None

    def cancel_active_interactions(self) -> None:
        """在切窗、失焦、隐藏或按 Esc 时统一清理所有活跃拖拽/缩放/框选状态。"""
        if self._resize_edge:
            self._resize_edge = ""
        self.view.cancel_active_interactions()
        self.dock.cancel_interaction()

    def _close_or_hide(self) -> None:
        """统一隐藏画板入口：先取消未完交互、藏起悬浮提示并落盘自动存档，再隐藏窗口。"""
        self.cancel_active_interactions()
        self.dock.hide_tooltip()
        self.flush_autosave()
        self.hide()

    def _mark_view_dirty(self) -> None:
        """仅标记视角/窗口变化待自动存档，不向图片编辑撤销栈压入多余记录。"""
        self._autosave_dirty = True
        self._file_dirty = True
        self._autosave_timer.start()

    def _capture_history_snapshot(
        self,
    ) -> Tuple[List[RefImageItem], Dict[str, bytes], Tuple[str, ...], Optional[Path]]:
        items = self.all_image_items()
        sel_ids = tuple(it.item_id for it in items if it.isSelected())
        return (
            [it.to_model() for it in items],
            {it.asset_name: it.raw_bytes for it in items},
            sel_ids,
            self._current_file,
        )

    def _prune_pixmap_cache(self) -> None:
        keep = set(self._history_baseline[1].keys())
        for snap in self._undo_stack:
            keep.update(snap[1].keys())
        for snap in self._redo_stack:
            keep.update(snap[1].keys())
        for k in list(self._pixmap_cache.keys()):
            if k not in keep:
                self._pixmap_cache.pop(k, None)

    def _reset_history(self) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._history_baseline = self._capture_history_snapshot()
        self._last_coalesce_kind = ""
        self._last_coalesce_at = 0.0
        self._last_coalesce_ids = ()
        self._prune_pixmap_cache()

    def _commit_history(self) -> None:
        if self._history_suspend:
            return
        cur = self._capture_history_snapshot()
        if cur[0] == self._history_baseline[0] and cur[3] == self._history_baseline[3]:
            return
        self._undo_stack.append(self._history_baseline)
        if len(self._undo_stack) > MAX_UNDO_STEPS:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._history_baseline = cur
        self._last_coalesce_kind = ""
        self._last_coalesce_ids = ()
        self._prune_pixmap_cache()

    def _commit_coalesced_change(
        self,
        kind: str,
        sel_ids: Tuple[str, ...],
        *,
        force_coalesce: bool = False,
    ) -> None:
        """将短时间窗（0.45s）内针对同一选区的连续微调或 Ctrl+滚轮缩放合并为单步撤销历史。"""
        now = time.monotonic()
        can_coalesce = (
            self._last_coalesce_kind == kind
            and bool(self._undo_stack)
            and sel_ids == self._last_coalesce_ids
            and (force_coalesce or (now - self._last_coalesce_at) <= 0.45)
        )
        if can_coalesce:
            self._history_baseline = self._capture_history_snapshot()
            self._redo_stack.clear()
        else:
            self._commit_history()
            self._last_coalesce_kind = kind
            self._last_coalesce_ids = sel_ids
        self._last_coalesce_at = now
        self._autosave_dirty = True
        self._file_dirty = True
        self.view.viewport().update()
        self._autosave_timer.start()

    def _nudge_selected(self, dx: float, dy: float, *, auto_repeat: bool = False) -> None:
        """像素级微调选中图片，并自动合并连续/长按方向键微调为单步撤销历史。"""
        selected = self.selected_image_items()
        if not selected:
            return
        for it in selected:
            it.setPos(it.pos() + QPointF(dx, dy))
        sel_ids = tuple(it.item_id for it in selected)
        self._commit_coalesced_change("nudge", sel_ids, force_coalesce=auto_repeat)

    def _restore_history_snapshot(
        self,
        snap: Tuple[List[RefImageItem], Dict[str, bytes], Tuple[str, ...], Optional[Path]],
    ) -> None:
        models, blobs, snap_selected_ids, snap_file = snap
        prev_items = self.all_image_items()
        prev_selected_ids = {it.item_id for it in prev_items if it.isSelected()}
        prev_all_ids = {it.item_id for it in prev_items}
        for it in prev_items:
            self._pixmap_cache[it.asset_name] = it.pixmap_copy

        self._history_suspend = True
        try:
            self._clear_focus_state()
            for it in prev_items:
                self.scene.removeItem(it)
            max_z = 1.0
            restored_items: List[RefPixmapItem] = []
            for m in models:
                raw = blobs.get(m.asset_name)
                if not raw:
                    continue
                cached_pix = self._pixmap_cache.get(m.asset_name)
                if cached_pix is not None and not cached_pix.isNull():
                    pix = QPixmap(cached_pix)
                else:
                    pix = _load_pixmap_with_exif(raw)
                    if pix.isNull():
                        continue
                    self._pixmap_cache[m.asset_name] = QPixmap(pix)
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
                restored_items.append(item)
                max_z = max(max_z, m.z)

            # 保留撤销前仍在场景中的选区；若撤销恢复了被删/被清空的图元，则选中新恢复的图元；否则回退快照选区
            kept_sel = [it for it in restored_items if it.item_id in prev_selected_ids]
            reappeared = [it for it in restored_items if it.item_id not in prev_all_ids]
            snap_sel_set = set(snap_selected_ids)
            snap_sel = [it for it in restored_items if it.item_id in snap_sel_set]
            for it in (kept_sel or reappeared or snap_sel):
                it.setSelected(True)

            self._current_file = snap_file
            self._z_counter = max_z + 1.0
            self._history_baseline = self._capture_history_snapshot()
            self._last_coalesce_kind = ""
            self._last_coalesce_at = 0.0
            self._last_coalesce_ids = ()
            self._autosave_dirty = True
            self._file_dirty = True
            self._prune_pixmap_cache()
            self._sync_dock()
            self._update_dock_visibility(immediate=False)
            self.view.viewport().update()
            self._autosave_timer.start()
        finally:
            self._history_suspend = False

    def undo(self, *, show_toast: bool = True) -> bool:
        if not self._undo_stack:
            return False
        prev = self._undo_stack.pop()
        self._redo_stack.append(self._capture_history_snapshot())
        self._restore_history_snapshot(prev)
        if show_toast:
            from i18n import t

            self._show_toast(t("board_undo_toast", self._lang), 900)
        return True

    def redo(self, *, show_toast: bool = True) -> bool:
        if not self._redo_stack:
            return False
        nxt = self._redo_stack.pop()
        self._undo_stack.append(self._capture_history_snapshot())
        self._restore_history_snapshot(nxt)
        if show_toast:
            from i18n import t

            self._show_toast(t("board_redo_toast", self._lang), 900)
        return True

    def _on_ctrl_wheel_scale(self, factor: float) -> None:
        targets = self.selected_image_items()
        if not targets:
            return
        self._history_suspend = True
        try:
            for it in targets:
                it.set_item_scale(it.scale_factor * factor)
        finally:
            self._history_suspend = False
        sel_ids = tuple(it.item_id for it in targets)
        self._commit_coalesced_change("wheel_scale", sel_ids, force_coalesce=False)
        self._show_toast(f"{int(round(targets[-1].scale_factor * 100))}%", 850)

    def _on_canvas_double_clicked(self, hit_item: object) -> None:
        """PureRef 王牌交互：双击单张图聚焦放大看细节，再次双击同一张图或空白处一键回到全局视角。"""
        # 若此前记录的聚焦图元已不存在（被删除/清空/撤销），先清理过期聚焦视角避免瞬移
        if self._focused_item_id and not any(it.item_id == self._focused_item_id for it in self.all_image_items()):
            self._clear_focus_state()

        if isinstance(hit_item, RefPixmapItem):
            if self._focused_item_id == hit_item.item_id and self._focus_prev_view is not None:
                prev_tr, prev_center = self._focus_prev_view
                self._clear_focus_state()
                self.view.setTransform(prev_tr)
                self.view.centerOn(prev_center)
                self._mark_view_dirty()
                return
            if not self._focused_item_id:
                center = self.view.mapToScene(self.view.viewport().rect().center())
                self._focus_prev_view = (QTransform(self.view.transform()), center)
            self._focused_item_id = hit_item.item_id
            rect = hit_item.image_scene_rect()
            pad = max(24.0, min(rect.width(), rect.height()) * 0.08)
            self.view.fitInView(rect.adjusted(-pad, -pad, pad, pad), Qt.AspectRatioMode.KeepAspectRatio)
            self.view.clamp_view_zoom()
            self._mark_view_dirty()
            return

        # 双击空白处：恢复原视角或全局适应所有图片
        if self._focus_prev_view is not None:
            prev_tr, prev_center = self._focus_prev_view
            self._clear_focus_state()
            self.view.setTransform(prev_tr)
            self.view.centerOn(prev_center)
            self._mark_view_dirty()
        else:
            self._clear_focus_state()
            self.fit_view()

    def _mark_dirty(self) -> None:
        self._commit_history()
        self._autosave_dirty = True
        self._file_dirty = True
        self._sync_dock()
        self._update_dock_visibility(immediate=False)
        self.view.viewport().update()
        self._autosave_timer.start()

    def ensure_autosave_loaded(self) -> None:
        if self._autosave_loaded:
            return
        self._autosave_loaded = True
        if self._autosave_path.is_file():
            try:
                # 强制套用当前屏幕的 1/4 屏默认大小，不沿用旧版存档里的过旧/过大几何尺寸
                self._load_from_qref(
                    self._autosave_path,
                    set_as_current=False,
                    show_toast=False,
                    restore_geometry=False,
                )
            except Exception:
                pass
        self._update_dock_visibility(immediate=True)

    def open_board(self) -> None:
        first_open = not self._autosave_loaded
        self.ensure_autosave_loaded()
        if first_open:
            self.setGeometry(compute_quarter_screen_rect())
            self._reposition_dock()
        self.show()
        self.raise_()
        self.activateWindow()
        self._update_dock_visibility(immediate=True)

    def _apply_always_on_top_flag(self, enabled: bool, *, preserve_geometry: bool = False) -> None:
        target = bool(enabled)
        if target == self._always_on_top:
            return
        self._always_on_top = target
        was_visible = self.isVisible()
        prev_geo = QRect(self.geometry())
        flags = Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if preserve_geometry:
            self.setGeometry(prev_geo)
        if was_visible:
            self.show()
            self.raise_()
            self.activateWindow()
            self.view.setFocus()

    def set_always_on_top(self, enabled: bool, *, show_toast: bool = True) -> None:
        self._always_on_top = bool(enabled)
        was_visible = self.isVisible()
        flags = Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if was_visible:
            self.show()
            self.raise_()
            self.activateWindow()
            self.view.setFocus()
        self._sync_dock()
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
        pix = _load_pixmap_with_exif(raw_bytes)
        if pix.isNull():
            return None
        item_id = new_item_id()
        ext = detect_image_extension(raw_bytes, fallback_ext=fallback_ext)
        asset_name = f"images/{item_id}{ext}"

        init_scale = 1.0
        if pix.width() > MAX_INIT_IMG_W or pix.height() > MAX_INIT_IMG_H:
            init_scale = min(MAX_INIT_IMG_W / float(pix.width()), MAX_INIT_IMG_H / float(pix.height()))

        self._pixmap_cache[asset_name] = QPixmap(pix)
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
        self._history_suspend = True
        try:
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
        finally:
            self._history_suspend = False
        if added:
            self._mark_dirty()
            self._show_toast(t("board_added_toast", self._lang, count=len(added)))

    def _on_image_dropped(self, pixmap: QPixmap, scene_pos: QPointF) -> None:
        from i18n import t

        it = self.add_image_from_pixmap(pixmap, scene_pos=scene_pos, select_item=True)
        if it is not None:
            self._show_toast(t("board_added_toast", self._lang, count=1))

    def paste_from_clipboard(self) -> int:
        from i18n import t

        cb = QApplication.clipboard()
        if cb is None:
            return 0
        md = cb.mimeData()
        added: List[RefPixmapItem] = []
        if md is not None and md.hasUrls():
            file_paths: List[Path] = []
            for url in md.urls():
                if url.isLocalFile():
                    fp = Path(url.toLocalFile())
                    if fp.is_file() and fp.suffix.lower() in SUPPORTED_IMAGE_SUFFIXES:
                        file_paths.append(fp)
            if file_paths:
                center = self.view.mapToScene(self.view.viewport().rect().center())
                self._history_suspend = True
                try:
                    for idx, fp in enumerate(file_paths):
                        offset_pt = QPointF(center.x() + idx * 24.0, center.y() + idx * 24.0)
                        it = self.add_image_from_path(fp, scene_pos=offset_pt, select_item=False)
                        if it is not None:
                            added.append(it)
                    if added:
                        self.scene.clearSelection()
                        for it in added:
                            it.setSelected(True)
                finally:
                    self._history_suspend = False
                if added:
                    self._mark_dirty()
        if not added:
            pix = cb.pixmap()
            if not pix.isNull():
                it = self.add_image_from_pixmap(pix)
                if it is not None:
                    added.append(it)
        if added:
            self._show_toast(t("board_added_toast", self._lang, count=len(added)))
        return len(added)

    def pack_grid(
        self,
        *,
        items: Optional[Sequence[RefPixmapItem]] = None,
        spacing: float = DEFAULT_PACK_SPACING,
        show_toast: bool = True,
    ) -> None:
        from i18n import t

        targets = list(items) if items is not None else (
            self.selected_image_items() if len(self.selected_image_items()) >= 2 else self.all_image_items()
        )
        if not targets:
            return

        # 严格以每张图的真实图片边界（不含旋转/缩放手柄 pad）排布，彻底消除虚高缝隙
        bounds = [it.image_scene_rect() for it in targets]
        union = bounds[0]
        for b in bounds[1:]:
            union = union.united(b)
        center = (union.center().x(), union.center().y())

        sizes = [(b.width(), b.height()) for b in bounds]
        coords = compute_pack_grid_layout(sizes, spacing=spacing, origin=center)
        for it, b, (tx, ty) in zip(targets, bounds, coords):
            dx = tx - b.left()
            dy = ty - b.top()
            it.setPos(it.pos() + QPointF(dx, dy))

        self._mark_dirty()
        if show_toast:
            self._show_toast(t("board_packed_toast", self._lang))

    def fit_view(self, *, selected_only: bool = False) -> None:
        self._clear_focus_state()
        selected = self.selected_image_items()
        if selected_only:
            targets = selected
        elif len(selected) >= 2:
            targets = selected
        else:
            targets = self.all_image_items()
        if not targets:
            self.view.resetTransform()
            self.view.centerOn(0.0, 0.0)
            self._mark_view_dirty()
            return
        union = targets[0].image_scene_rect()
        for it in targets[1:]:
            union = union.united(it.image_scene_rect())
        margin = max(28.0, min(union.width(), union.height()) * 0.08)
        self.view.fitInView(union.adjusted(-margin, -margin, margin, margin), Qt.AspectRatioMode.KeepAspectRatio)
        self.view.clamp_view_zoom()
        self._mark_view_dirty()

    def delete_selected(self) -> int:
        selected = self.selected_image_items()
        if not selected:
            return 0
        removed_ids = {it.item_id for it in selected}
        if self._focused_item_id and self._focused_item_id in removed_ids:
            self._clear_focus_state()
        for it in selected:
            self.scene.removeItem(it)
        self._mark_dirty()
        return len(selected)

    def bring_selected_to_front(self) -> None:
        selected = self.selected_image_items()
        if not selected:
            return
        for it in selected:
            self._z_counter += 1.0
            it.setZValue(self._z_counter)
        self._mark_dirty()

    def send_selected_to_back(self) -> None:
        all_items = self.all_image_items()
        selected = self.selected_image_items()
        if not all_items or not selected:
            return
        min_z = min(it.zValue() for it in all_items)
        # 按倒序依次向下排布，保证选区内图层原有的相对上下顺序不被颠倒
        for idx, it in enumerate(reversed(selected), start=1):
            it.setZValue(min_z - idx)
        self._mark_dirty()

    def _on_image_bytes_dropped(self, raw_bytes: bytes, scene_pos: QPointF) -> None:
        item = self.add_image_from_bytes(raw_bytes, scene_pos=scene_pos)
        if item is not None:
            self.scene.clearSelection()
            item.setSelected(True)
            self._mark_dirty()

    def _on_web_image_dropped(self, candidates: List[str], referer: str, scene_pos: QPointF) -> None:
        if self._closing or not candidates:
            return
        self._show_toast("Fetching web image…" if self._lang == "en" else "正在加载网页图片…", 8000)
        generation = self._board_generation
        worker = _WebImageFetchWorker(candidates, referer, scene_pos, None)
        self._web_fetch_workers.append(worker)

        def _cleanup(w: _WebImageFetchWorker = worker) -> None:
            if w in self._web_fetch_workers:
                self._web_fetch_workers.remove(w)
            w.deleteLater()

        def _on_ok(raw: bytes, pos: QPointF) -> None:
            if self._closing or generation != self._board_generation:
                return
            item = self.add_image_from_bytes(raw, scene_pos=pos)
            if item is not None:
                self.scene.clearSelection()
                item.setSelected(True)
                self._mark_dirty()
                from i18n import t

                self._show_toast(t("board_added_toast", self._lang, count=1), 1200)
            else:
                self._on_drop_unsupported("remote_fetch_failed")

        def _on_fail(reason: str) -> None:
            if not self._closing and generation == self._board_generation:
                self._on_drop_unsupported(reason)

        worker.fetched.connect(_on_ok)
        worker.failed.connect(_on_fail)
        worker.finished.connect(_cleanup)
        worker.start()

    def _on_drop_unsupported(self, reason: str) -> None:
        if reason in ("remote_url", "remote_fetch_failed"):
            msg = (
                "Could not fetch web image (hotlink/login blocked) — right-click Copy Image then Ctrl+V."
                if self._lang == "en"
                else "无法直接抓取该网页图片（可能受防盗链或登录限制），请右键复制图片后按 Ctrl+V"
            )
        else:
            msg = (
                "Unsupported file format — drop PNG/JPG/WebP/BMP or .qref files."
                if self._lang == "en"
                else "不支持该文件格式，请拖入图片文件或 .qref 画板文件"
            )
        self._show_toast(msg, 2800)

    def _export_items_to_temp_paths(self, items: Sequence[RefPixmapItem], *, apply_transform: bool = False) -> List[str]:
        import uuid

        export_dir = Path(tempfile.gettempdir()) / "QuickAsk" / "refboard_export"
        export_dir.mkdir(parents=True, exist_ok=True)
        out: List[str] = []
        stamp = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        for it in items:
            if apply_transform and (abs(it.rotation_deg) >= 0.01 or it.flip_x or it.flip_y):
                rot_tag = int(round(it.rotation_deg * 10.0)) % 3600
                fp = export_dir / f"{it.item_id}_r{rot_tag}_fx{int(it.flip_x)}_fy{int(it.flip_y)}_{stamp}.png"
                if not it.rendered_pixmap().save(str(fp), "PNG"):
                    continue
            else:
                ext = detect_image_extension(it.raw_bytes)
                fp = export_dir / f"{it.item_id}_{stamp}{ext}"
                try:
                    fp.write_bytes(it.raw_bytes)
                except OSError:
                    continue
            out.append(str(fp))
        return out

    def send_selected_to_ai(self) -> List[str]:
        targets = self.selected_image_items() or self.all_image_items()[:1]
        if not targets:
            return []
        paths = self._export_items_to_temp_paths(targets, apply_transform=True)
        if paths:
            self.ask_ai_requested.emit(paths)
        return paths

    def pop_selected_as_pins(self) -> List[str]:
        targets = self.selected_image_items()
        if not targets:
            return []
        paths = self._export_items_to_temp_paths(targets, apply_transform=True)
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
        cb.setPixmap(targets[-1].rendered_pixmap())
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
            # 同步当前基线中的工程文件关联，确保后续误清空后撤销仍能找回原工程文件路径
            self._history_baseline = (
                self._history_baseline[0],
                self._history_baseline[1],
                self._history_baseline[2],
                saved,
            )
        if saved == self._autosave_path.resolve():
            self._autosave_dirty = False
        else:
            self._file_dirty = False
        self._sync_dock()
        if show_toast:
            self._show_toast(t("board_saved_toast", self._lang, name=saved.name), 1500)
        return saved

    def flush_autosave(self) -> None:
        self._autosave_timer.stop()
        if not self._autosave_dirty and self._autosave_path.is_file():
            return
        try:
            self.save_to_qref(self._autosave_path, set_as_current=False, show_toast=False)
        except Exception:
            pass

    def _load_from_qref(
        self,
        source: Path,
        *,
        set_as_current: bool = True,
        show_toast: bool = True,
        restore_geometry: bool = False,
    ) -> List[str]:
        from i18n import t

        doc, blobs, warnings = load_qref(source)
        self.clear_board(reset_file=False, mark_dirty=False)
        self._pixmap_cache.clear()

        max_z = 1.0
        for m in doc.items:
            raw = blobs.get(m.asset_name)
            if not raw:
                warnings.append(f"缺少图片资源 {m.asset_name}，已跳过图元 {m.item_id}")
                continue
            pix = _load_pixmap_with_exif(raw)
            if pix.isNull():
                warnings.append(f"图片解码失败 {m.asset_name}，已跳过图元 {m.item_id}")
                continue
            self._pixmap_cache[m.asset_name] = QPixmap(pix)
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
        self._apply_always_on_top_flag(doc.always_on_top, preserve_geometry=not restore_geometry)
        if restore_geometry and doc.window_geometry is not None:
            gx, gy, gw, gh = doc.window_geometry
            self.resize(max(MIN_BOARD_W, gw), max(MIN_BOARD_H, gh))
            screen = QGuiApplication.screenAt(QPoint(gx + gw // 2, gy + gh // 2))
            if screen is not None:
                self.move(gx, gy)
        self.view.resetTransform()
        self.view.set_zoom(doc.view_zoom, emit_signal=False)
        self.view.centerOn(doc.view_center_x, doc.view_center_y)

        if set_as_current:
            self._current_file = Path(source).resolve()
        self._autosave_dirty = False
        self._file_dirty = False
        self._clear_focus_state()
        self._reset_history()
        self._sync_dock()
        self._update_dock_visibility(immediate=True)
        if warnings:
            if self._lang == "en":
                msg = f"Opened {Path(source).name} ({len(warnings)} damaged item(s) skipped)"
            else:
                msg = f"已打开 {Path(source).name}（跳过 {len(warnings)} 项损坏或异常资源）"
            self._show_toast(msg, 2800)
        elif show_toast:
            self._show_toast(t("board_opened_toast", self._lang, name=Path(source).name), 1500)
        return warnings

    def open_qref_file(self, path: Path) -> bool:
        if self._file_dirty or (self._current_file is None and self.all_image_items()):
            buttons = QMessageBox.StandardButton
            en = self._lang == "en"
            choice = QMessageBox.question(
                self, "RefBoard" if en else "参考图画板",
                "Save the current board before opening another?" if en else "打开其他画板前，是否保存当前画板？",
                buttons.Save | buttons.Discard | buttons.Cancel, buttons.Cancel)
            if choice != buttons.Discard and (choice != buttons.Save or not self.save_qref_dialog()):
                return False
        try:
            self._load_from_qref(path, set_as_current=True, show_toast=True, restore_geometry=False)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            if self._lang == "en":
                self._show_toast(f"Failed to open board: {exc}", 2600)
            else:
                self._show_toast(f"无法打开画板：{exc}", 2600)
            return False
        self._autosave_dirty = True
        self._autosave_timer.start()
        return True

    def clear_board(self, *, reset_file: bool = True, mark_dirty: bool = True) -> None:
        self._board_generation += 1
        self._clear_focus_state()
        for it in self.all_image_items():
            self.scene.removeItem(it)
        self._z_counter = 1.0
        if reset_file:
            self._current_file = None
        if mark_dirty:
            self._mark_dirty()
        else:
            self._sync_dock()
            self._update_dock_visibility(immediate=True)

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

    def save_qref_dialog(self, *, force_prompt: bool = False) -> Optional[Path]:
        from i18n import t

        if not force_prompt and self._current_file is not None:
            target = self._current_file
        else:
            default_name = str(self._current_file) if self._current_file else f"QuickAsk_Board{QREF_EXTENSION}"
            fp, _ = QFileDialog.getSaveFileName(
                self,
                t("board_save_dialog_title", self._lang),
                default_name,
                t("board_qref_filter", self._lang),
            )
            if not fp:
                return None
            target = Path(fp)
            if target.suffix.lower() != QREF_EXTENSION:
                target = target.with_name(target.name + QREF_EXTENSION)
        try:
            return self.save_to_qref(target, set_as_current=True, show_toast=True)
        except (OSError, ValueError) as exc:
            if self._lang == "en":
                self._show_toast(f"Failed to save board: {exc}", 2600)
            else:
                self._show_toast(f"保存画板失败：{exc}", 2600)
            return None

    def _on_dock_action(self, key: str) -> None:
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
            self._close_or_hide()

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
                MenuRowSpec(
                    "toggle",
                    t("board_toggle_dock", self._lang),
                    icon="board",
                    shortcut="Tab",
                    checked=self._dock_pinned,
                    callback=lambda: self.set_dock_pinned(not self._dock_pinned),
                ),
                MenuRowSpec("action", t("board_reset_window", self._lang), icon="reset", callback=self.reset_to_quarter_screen),
                MenuRowSpec("segments", t("pin_opacity", self._lang), icon="opacity", segments=opacity_segments),
                MenuRowSpec("separator"),
                MenuRowSpec("action", t("board_close", self._lang), icon="close", shortcut="Esc", danger=True, callback=self._close_or_hide),
            ]
        return CompactContextMenu(rows, is_light=self._is_light)

    def _open_context_menu(self, global_pos: QPoint, hit_item: object) -> None:
        self.dock.hide_tooltip()
        if self._active_menu is not None:
            try:
                self._active_menu.close()
            except Exception:
                pass
            self._active_menu = None
        self._active_menu = self.build_context_menu(hit_item)
        self._active_menu.popup_at(global_pos)

    def _transform_selected(self, op: str) -> None:
        targets = self.selected_image_items()
        if not targets:
            return
        self._history_suspend = True
        try:
            for it in targets:
                if op == "rotate":
                    it.rotate_by(90.0)
                elif op == "flip_h":
                    it.toggle_flip_x()
                elif op == "flip_v":
                    it.toggle_flip_y()
                elif op == "reset":
                    it.reset_transform_state()
        finally:
            self._history_suspend = False
        self._mark_dirty()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        eff_mods = mods & ~Qt.KeyboardModifier.KeypadModifier
        if eff_mods & Qt.KeyboardModifier.ControlModifier:
            if eff_mods == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
                if key == Qt.Key.Key_Z:
                    self.redo()
                    event.accept()
                    return
                if key == Qt.Key.Key_S:
                    self.save_qref_dialog(force_prompt=True)
                    event.accept()
                    return
            elif eff_mods == Qt.KeyboardModifier.ControlModifier:
                if key == Qt.Key.Key_Z:
                    self.undo()
                    event.accept()
                    return
                if key == Qt.Key.Key_Y:
                    self.redo()
                    event.accept()
                    return
                if key == Qt.Key.Key_V:
                    self.paste_from_clipboard()
                    event.accept()
                    return
                if key == Qt.Key.Key_A:
                    for it in self.all_image_items():
                        it.setSelected(True)
                    event.accept()
                    return
                if key == Qt.Key.Key_C:
                    self.copy_selected_image()
                    event.accept()
                    return
                if key == Qt.Key.Key_S:
                    self.save_qref_dialog(force_prompt=False)
                    event.accept()
                    return
                if key == Qt.Key.Key_O:
                    self.open_qref_dialog()
                    event.accept()
                    return
            # 未命中的 Ctrl 组合键（如 Ctrl+R）绝不穿透到单键分支
            super().keyPressEvent(event)
            return

        # 方向键像素级微调选中图片（常规 4px，按住 Shift 20px）；拦截翻页键防止隐藏滚动条滚动画布
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            non_shift_mods = eff_mods & ~Qt.KeyboardModifier.ShiftModifier
            if non_shift_mods == Qt.KeyboardModifier.NoModifier:
                step = 20.0 if (eff_mods & Qt.KeyboardModifier.ShiftModifier) else 4.0
                dx = -step if key == Qt.Key.Key_Left else (step if key == Qt.Key.Key_Right else 0.0)
                dy = -step if key == Qt.Key.Key_Up else (step if key == Qt.Key.Key_Down else 0.0)
                self._nudge_selected(dx, dy, auto_repeat=event.isAutoRepeat())
            event.accept()
            return
        if key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            event.accept()
            return

        # 所有单键快捷键严格要求无修饰键（忽略小键盘修饰），防止 Alt+P / Shift+Tab 等误触发
        if eff_mods != Qt.KeyboardModifier.NoModifier:
            super().keyPressEvent(event)
            return

        if key == Qt.Key.Key_Tab:
            self.set_dock_pinned(not self._dock_pinned)
            event.accept()
            return
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selected()
            return
        if key == Qt.Key.Key_R:
            self._transform_selected("rotate")
            return
        if key == Qt.Key.Key_H:
            self._transform_selected("flip_h")
            return
        if key == Qt.Key.Key_V:
            self._transform_selected("flip_v")
            return
        if key == Qt.Key.Key_G:
            self.pack_grid()
            return
        if key == Qt.Key.Key_F:
            self.fit_view()
            return
        if key == Qt.Key.Key_P:
            self.set_always_on_top(not self._always_on_top)
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.selected_image_items():
                self.send_selected_to_ai()
                return
        if key == Qt.Key.Key_Escape:
            if self.view.is_box_selecting or self._resize_edge or self.dock._dragging:
                self.cancel_active_interactions()
                event.accept()
                return
            if self.selected_image_items():
                self.scene.clearSelection()
                return
            self._close_or_hide()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # 无边框四边与角落非阻塞缩放 + 顶部热区悬浮胶囊唤出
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

    def _edge_cursor(self, edge: str):
        cursors = {
            "tl": Qt.CursorShape.SizeFDiagCursor,
            "br": Qt.CursorShape.SizeFDiagCursor,
            "tr": Qt.CursorShape.SizeBDiagCursor,
            "bl": Qt.CursorShape.SizeBDiagCursor,
            "l": Qt.CursorShape.SizeHorCursor,
            "r": Qt.CursorShape.SizeHorCursor,
            "t": Qt.CursorShape.SizeVerCursor,
            "b": Qt.CursorShape.SizeVerCursor,
        }
        return cursors.get(edge, Qt.CursorShape.ArrowCursor)

    def _apply_resize_drag(self, global_pos: QPoint) -> None:
        delta = global_pos - self._resize_start_global
        g = QRect(self._resize_start_geo)
        if "r" in self._resize_edge:
            g.setRight(max(g.left() + MIN_BOARD_W, g.right() + delta.x()))
        if "b" in self._resize_edge:
            g.setBottom(max(g.top() + MIN_BOARD_H, g.bottom() + delta.y()))
        if "l" in self._resize_edge:
            g.setLeft(min(g.right() - MIN_BOARD_W, g.left() + delta.x()))
        if "t" in self._resize_edge:
            g.setTop(min(g.bottom() - MIN_BOARD_H, g.top() + delta.y()))
        self.setGeometry(g)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.view.viewport():
            et = event.type()
            if et == QEvent.Type.MouseMove:
                gpos = event.globalPosition().toPoint()
                win_pos = self.mapFromGlobal(gpos)
                if self._resize_edge:
                    if not (event.buttons() & Qt.MouseButton.LeftButton):
                        self._resize_edge = ""
                        self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)
                        self._mark_view_dirty()
                        return True
                    self._apply_resize_drag(gpos)
                    return True

                in_hotzone = (0 <= win_pos.y() <= DOCK_HOTZONE_Y) and (0 <= win_pos.x() <= self.width())
                if in_hotzone != self._top_hotzone_active:
                    self._top_hotzone_active = in_hotzone
                    self._update_dock_visibility(immediate=False)

                if not (event.buttons() & (Qt.MouseButton.LeftButton | Qt.MouseButton.RightButton | Qt.MouseButton.MiddleButton)):
                    edge = self._detect_resize_edge(win_pos)
                    if edge:
                        self.view.viewport().setCursor(self._edge_cursor(edge))
                    elif not self.view._space_held:
                        self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            elif et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                gpos = event.globalPosition().toPoint()
                win_pos = self.mapFromGlobal(gpos)
                edge = self._detect_resize_edge(win_pos)
                if edge:
                    self._resize_edge = edge
                    self._resize_start_global = gpos
                    self._resize_start_geo = self.geometry()
                    return True
            elif et == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                if self._resize_edge:
                    self._resize_edge = ""
                    self._mark_dirty()
                    return True
            elif et == QEvent.Type.Leave:
                self._top_hotzone_active = False
                self._update_dock_visibility(immediate=False)
        return super().eventFilter(watched, event)

    def moveEvent(self, event) -> None:
        self.dock.hide_tooltip()
        super().moveEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.dock.hide_tooltip()
        self._reposition_dock()

    def changeEvent(self, event) -> None:
        et = event.type()
        if et == QEvent.Type.WindowDeactivate or (et == QEvent.Type.ActivationChange and not self.isActiveWindow()):
            self.cancel_active_interactions()
            self.dock.hide_tooltip()
        super().changeEvent(event)

    def leaveEvent(self, event) -> None:
        if not self.dock.underMouse():
            self._top_hotzone_active = False
            self._dock_hovered = False
            self._update_dock_visibility(immediate=False)
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self.cancel_active_interactions()
        self.dock.hide_tooltip()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._closing = True
        for w in list(self._web_fetch_workers):
            try:
                w.requestInterruption()
            except Exception:
                pass
        self.cancel_active_interactions()
        self.dock.dispose_tooltip()
        self.flush_autosave()
        if self._active_menu is not None:
            try:
                self._active_menu.close()
            except Exception:
                pass
            self._active_menu = None
        super().closeEvent(event)


def _view_draw_foreground(self: RefBoardView, painter: QPainter, _rect: QRectF) -> None:
    """在画布前景层绘制：自绘无残影 Shift 框选框、顶边极淡唤出感应线、空态提示与状态 Toast。"""
    parent = self.parent()
    if not isinstance(parent, RefBoardWindow):
        return
    from i18n import t

    painter.save()
    painter.resetTransform()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    vw, vh = float(self.viewport().width()), float(self.viewport().height())

    # 1. Shift+左键自定义极简半透明框选矩形（零条纹残影）
    if self._box_selecting:
        box = self.selection_box_viewport_rect()
        if box.width() >= 2.0 or box.height() >= 2.0:
            if parent._is_light:
                fill = QColor(37, 99, 235, 24)
                stroke = QColor(37, 99, 235, 195)
            else:
                fill = QColor(148, 197, 255, 28)
                stroke = QColor(148, 197, 255, 215)
            painter.setBrush(fill)
            painter.setPen(QPen(stroke, 1.2))
            painter.drawPath(smooth_rect(box, 3.0))

    # 2. 当悬浮胶囊自动隐藏时，顶部居中绘制一条极轻的微光感应短杠（不挡图、提示可悬停唤出）
    if parent.item_count > 0 and not parent.dock.isVisible():
        bar_w, bar_h = 30.0, 2.6
        bar_r = QRectF((vw - bar_w) * 0.5, 5.0, bar_w, bar_h)
        bar_col = QColor(15, 23, 42, 42) if parent._is_light else QColor(255, 255, 255, 42)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bar_col)
        painter.drawRoundedRect(bar_r, 1.3, 1.3)

    # 3. 空态居中引导提示（提升可读对比度）
    if parent.item_count == 0:
        title_col = QColor(15, 23, 42, 165) if parent._is_light else QColor(241, 244, 249, 178)
        sub_col = QColor(51, 65, 85, 136) if parent._is_light else QColor(154, 164, 184, 152)
        ft = QFont("Microsoft YaHei UI", 10)
        ft.setWeight(QFont.Weight.Medium)
        painter.setFont(ft)
        painter.setPen(title_col)
        painter.drawText(QRectF(20.0, vh * 0.5 - 24.0, vw - 40.0, 24.0), Qt.AlignmentFlag.AlignCenter, t("board_empty_hint", parent._lang))

        fs = QFont("Microsoft YaHei UI", 8)
        painter.setFont(fs)
        painter.setPen(sub_col)
        painter.drawText(QRectF(20.0, vh * 0.5 + 3.0, vw - 40.0, 20.0), Qt.AlignmentFlag.AlignCenter, t("board_empty_sub", parent._lang))

    # 4. 底部 2:1 留白状态 Toast 胶囊
    if parent._toast_text:
        ftoast = QFont("Microsoft YaHei UI", 9)
        ftoast.setWeight(QFont.Weight.Medium)
        painter.setFont(ftoast)
        fm = QFontMetrics(ftoast)
        tw = fm.horizontalAdvance(parent._toast_text) + 22.0
        th = fm.height() + 10.0
        pill = QRectF((vw - tw) * 0.5, vh - th - 14.0, tw, th)
        if parent._is_light:
            bg = QColor(253, 254, 255, 248)
            bd = QColor(15, 23, 42, 32)
            fg = QColor("#111827")
            hi = QColor(255, 255, 255, 224)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(15, 23, 42, 24))
            painter.drawPath(smooth_rect(pill.adjusted(0.0, 1.5, 0.0, 2.5), 9.0))
        else:
            bg = QColor(18, 21, 28, 240)
            bd = QColor(255, 255, 255, 34)
            fg = QColor("#F1F4F9")
            hi = QColor(255, 255, 255, 28)
        painter.setBrush(bg)
        painter.setPen(QPen(bd, 1.0))
        painter.drawPath(smooth_rect(pill, 8.5))
        painter.setPen(QPen(hi, 1.0))
        painter.drawLine(QPointF(pill.left() + 8.5, pill.top() + 1.0), QPointF(pill.right() - 8.5, pill.top() + 1.0))
        painter.setPen(fg)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, parent._toast_text)

    # 在视口坐标下只清除窗口四角，不改变画板图片、选区或导出数据。
    frame = QRectF(0, 0, vw, vh)
    outside = smooth_rect(frame, 16.0)
    outside.addRect(frame)  # OddEvenFill 仅保留外框和曲线之间的区域
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    painter.fillPath(outside, Qt.GlobalColor.transparent)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    border = QColor(15, 23, 42, 34) if parent._is_light else QColor(255, 255, 255, 30)
    painter.setPen(QPen(border, 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(smooth_rect(frame.adjusted(0.5, 0.5, -0.5, -0.5), 15.5))
    painter.restore()


RefBoardView.drawForeground = _view_draw_foreground  # type: ignore[method-assign]
