# -*- coding: utf-8 -*-
"""
生成 QuickAsk 高定冷玻璃风格多分辨率应用图标（assets/quickask.ico 与 assets/quickask.png）。
基于 Elevated UI 冷玻璃暗色阶梯规范：
- 4x 超采样矢量绘制 + 平滑抗锯齿下采样；
- 深海午夜蓝灰渐变基底 + 左上冷光透射 + 顶部 1px 发丝内高光；
- 几何圆环 Q 品牌符号 + 青蓝至翡翠绿微光尾标 + 四角微星。
零第三方图像库依赖，仅使用 PyQt5 与 Python 标准库 struct。
"""

from __future__ import annotations

import math
from pathlib import Path
import struct
import sys
from typing import List, Tuple

from PyQt6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"


def _squircle_path(rect: QRectF, radius_ratio: float = 0.24) -> QPainterPath:
    """绘制柔和连续曲率超椭圆矩形（Apple 风格圆角方砖）。"""
    path = QPainterPath()
    r = min(rect.width(), rect.height()) * radius_ratio
    path.addRoundedRect(rect, r, r)
    return path


def _sparkle_path(cx: float, cy: float, r_outer: float, r_inner: float) -> QPainterPath:
    """绘制克制锐利的四角微星光点。"""
    path = QPainterPath()
    pts: List[QPointF] = []
    for i in range(8):
        angle = i * math.pi / 4.0 - math.pi / 2.0
        r = r_outer if i % 2 == 0 else r_inner
        pts.append(QPointF(cx + math.cos(angle) * r, cy + math.sin(angle) * r))
    path.moveTo(pts[0])
    for i in range(0, 8, 2):
        ctrl = pts[(i + 1) % 8]
        nxt = pts[(i + 2) % 8]
        path.quadTo(ctrl, nxt)
    path.closeSubpath()
    return path


def render_icon_image(size: int = 256) -> QImage:
    """以 4 倍超采样渲染指定像素尺寸的透明底高定应用图标。"""
    scale = 4 if size <= 256 else 2
    canvas_size = size * scale
    img = QImage(canvas_size, canvas_size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    s = float(canvas_size)
    pad = s * 0.055
    card = QRectF(pad, pad, s - 2 * pad, s - 2 * pad)
    card_path = _squircle_path(card, 0.245)

    # 1. 极克制的微距接触底影（多层柔化，避免透明底上出现生硬灰片）
    if size >= 48:
        for step, alpha in ((0.016, 22), (0.010, 32)):
            shadow_rect = QRectF(card.left(), card.top() + s * step, card.width(), card.height())
            shadow_path = _squircle_path(shadow_rect, 0.245)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(2, 6, 16, alpha))
            p.drawPath(shadow_path)

    # 2. 裁切至圆角冷玻璃壳体内部
    p.save()
    p.setClipPath(card_path)

    # 深海午夜基底渐变（拒绝死黑 #000，构建清晰明度阶梯）
    bg_grad = QLinearGradient(card.left(), card.top(), card.right(), card.bottom())
    bg_grad.setColorAt(0.0, QColor("#1A2234"))
    bg_grad.setColorAt(0.45, QColor("#101522"))
    bg_grad.setColorAt(1.0, QColor("#090C14"))
    p.fillRect(card, bg_grad)

    # 左上冷蓝玻璃透射光晕
    glow_tl = QRadialGradient(
        QPointF(card.left() + card.width() * 0.22, card.top() + card.height() * 0.16),
        card.width() * 0.72,
    )
    glow_tl.setColorAt(0.0, QColor(56, 189, 248, 64))
    glow_tl.setColorAt(0.50, QColor(59, 130, 246, 22))
    glow_tl.setColorAt(1.0, QColor(59, 130, 246, 0))
    p.fillRect(card, glow_tl)

    # 右下翡翠微光映衬（呼应 Q 尾标语义点缀色）
    glow_br = QRadialGradient(
        QPointF(card.left() + card.width() * 0.78, card.top() + card.height() * 0.80),
        card.width() * 0.52,
    )
    glow_br.setColorAt(0.0, QColor(52, 211, 153, 52))
    glow_br.setColorAt(0.55, QColor(56, 189, 248, 16))
    glow_br.setColorAt(1.0, QColor(52, 211, 153, 0))
    p.fillRect(card, glow_br)

    # 顶部极浅玻璃折光幕（模拟高端磨砂玻璃弧面反光）
    sheen = QLinearGradient(0, card.top(), 0, card.top() + card.height() * 0.42)
    sheen.setColorAt(0.0, QColor(255, 255, 255, 26))
    sheen.setColorAt(0.55, QColor(255, 255, 255, 6))
    sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillRect(QRectF(card.left(), card.top(), card.width(), card.height() * 0.42), sheen)

    # 3. 核心符号：精准几何圆环 Q + 蓝绿渐变斜切尾标
    cx = s * 0.485
    cy = s * 0.485
    ring_r = s * 0.228
    stroke_w = s * (0.095 if size <= 24 else 0.084)

    # Q 环背后极克制环境辉光
    halo = QRadialGradient(QPointF(cx, cy), ring_r * 1.65)
    halo.setColorAt(0.0, QColor(56, 189, 248, 30))
    halo.setColorAt(1.0, QColor(56, 189, 248, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(halo)
    p.drawEllipse(QPointF(cx, cy), ring_r * 1.65, ring_r * 1.65)

    # Q 环主体投影（增强浮雕层次）
    p.setBrush(Qt.BrushStyle.NoBrush)
    ring_shadow_pen = QPen(QColor(0, 0, 0, 90), stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(ring_shadow_pen)
    p.drawEllipse(QPointF(cx, cy + s * 0.018), ring_r, ring_r)

    # Q 环主体（银白冷金属微渐变）
    ring_grad = QLinearGradient(cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r)
    ring_grad.setColorAt(0.0, QColor("#FFFFFF"))
    ring_grad.setColorAt(0.55, QColor("#E2E8F0"))
    ring_grad.setColorAt(1.0, QColor("#CBD5E1"))
    ring_pen = QPen(QBrush(ring_grad), stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(ring_pen)
    # 留出以 -45° 为中心严格对称的微缺口，让青绿斜切尾标精准居中穿出
    arc_rect = QRectF(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2)
    # Qt 角度单位为 1/16 度，0° 在 3 点钟，逆时针为正；起点 -18°、跨度 306° -> 终点 -72°，关于 -45° 严格对称
    p.drawArc(arc_rect, int((-18) * 16), int(306 * 16))

    # 青蓝 → 翡翠绿渐变斜切尾标（严格沿 45° 对角轴线穿出）
    tail_p1 = QPointF(cx + ring_r * 0.30, cy + ring_r * 0.30)
    tail_p2 = QPointF(cx + ring_r * 1.18, cy + ring_r * 1.18)
    tail_grad = QLinearGradient(tail_p1, tail_p2)
    tail_grad.setColorAt(0.0, QColor("#38BDF8"))
    tail_grad.setColorAt(1.0, QColor("#34D399"))

    tail_shadow = QPen(QColor(0, 0, 0, 85), stroke_w * 0.94, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(tail_shadow)
    p.drawLine(QPointF(tail_p1.x(), tail_p1.y() + s * 0.016), QPointF(tail_p2.x(), tail_p2.y() + s * 0.016))

    tail_pen = QPen(QBrush(tail_grad), stroke_w * 0.94, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(tail_pen)
    p.drawLine(tail_p1, tail_p2)

    # 右上角克制的冷青蓝四角微星（象征 AI 灵感，仅在 >= 24px 绘制防小图标糊成噪点）
    if size >= 24:
        sp_x = card.right() - card.width() * 0.215
        sp_y = card.top() + card.height() * 0.215
        sp_r = s * 0.068
        sp_path = _sparkle_path(sp_x, sp_y, sp_r, sp_r * 0.22)
        sp_grad = QLinearGradient(sp_x - sp_r, sp_y - sp_r, sp_x + sp_r, sp_y + sp_r)
        sp_grad.setColorAt(0.0, QColor("#E0F2FE"))
        sp_grad.setColorAt(0.55, QColor("#38BDF8"))
        sp_grad.setColorAt(1.0, QColor("#34D399"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sp_grad)
        p.drawPath(sp_path)

    p.restore()

    # 4. 外壳 1px 冷玻璃发丝内高光描边（顶部亮、底部柔暗）
    border_w = max(1.0 * scale, s * 0.014)
    inset_card = card.adjusted(border_w * 0.5, border_w * 0.5, -border_w * 0.5, -border_w * 0.5)
    inset_path = _squircle_path(inset_card, 0.24)
    border_grad = QLinearGradient(inset_card.left(), inset_card.top(), inset_card.left(), inset_card.bottom())
    border_grad.setColorAt(0.0, QColor(255, 255, 255, 76))
    border_grad.setColorAt(0.38, QColor(148, 163, 184, 34))
    border_grad.setColorAt(1.0, QColor(56, 189, 248, 36))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QBrush(border_grad), border_w))
    p.drawPath(inset_path)

    p.end()

    return img.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _image_to_png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def write_ico(out_path: Path, sizes: Tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)) -> None:
    """将多尺寸 PNG 帧写入标准 Windows Vista+ 多分辨率 ICO 文件。"""
    entries: List[Tuple[int, bytes]] = []
    for sz in sizes:
        img = render_icon_image(sz)
        entries.append((sz, _image_to_png_bytes(img)))

    header = struct.pack("<HHH", 0, 1, len(entries))
    dir_entries = bytearray()
    payload = bytearray()
    offset = 6 + 16 * len(entries)

    for sz, png_data in entries:
        dim = 0 if sz >= 256 else sz
        dir_entries += struct.pack(
            "<BBBBHHII",
            dim,
            dim,
            0,
            0,
            1,
            32,
            len(png_data),
            offset,
        )
        payload += png_data
        offset += len(png_data)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(header + bytes(dir_entries) + bytes(payload))


def main() -> int:
    _app = QApplication.instance() or QApplication(sys.argv)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    ico_path = ASSETS_DIR / "quickask.ico"
    png_path = ASSETS_DIR / "quickask.png"
    write_ico(ico_path)
    render_icon_image(256).save(str(png_path), "PNG")

    print(f"Generated: {ico_path} ({ico_path.stat().st_size} bytes)")
    print(f"Generated: {png_path} ({png_path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
