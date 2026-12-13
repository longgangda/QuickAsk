"""QuickAsk 自绘控件的圆角，与网页的 corner-shape: squircle 对齐。"""

from PyQt6.QtCore import QRect, QRectF
from PyQt6.QtGui import QPainterPath


def nested_radius(outer: float, distance: float) -> float:
    """distance 从外轮廓量到内控件外缘，已包含外层描边。"""
    if distance <= outer / 2:
        return outer - distance
    if distance <= 1.25 * outer:
        return outer / 2
    if distance < 2 * outer:
        return outer / 2 + (distance - 1.25 * outer) * (2 / 3)
    return outer


def smooth_rect(rect: QRectF | QRect, radius: float) -> QPainterPath:
    """每角用两段对称三次贝塞尔曲线近似四次超椭圆，接直线处曲率为零。"""
    box = QRectF(rect)
    path = QPainterPath()
    if box.isEmpty():
        return path
    r = min(radius, box.width() / 2, box.height() / 2)
    if r <= 0:
        path.addRect(box)
        return path

    # 单位角从 (0, 1) 到 (1, 0)。对角点满足 2*a**4 = 1。
    # 前两个控制点与直边共线，第二个在对角点的切线上，首个按半程点拟合。
    a = 2 ** -0.25
    mid = a * r
    tangent = (2 * a - 1) * r
    lead = 0.443590111 * r
    x, y, right, bottom = box.left(), box.top(), box.right(), box.bottom()
    x1, x2 = x + r, right - r
    y1, y2 = y + r, bottom - r
    path.moveTo(x1, y)
    path.lineTo(x2, y)
    path.cubicTo(x2 + lead, y, x2 + tangent, y, x2 + mid, y1 - mid)
    path.cubicTo(right, y1 - tangent, right, y1 - lead, right, y1)
    path.lineTo(right, y2)
    path.cubicTo(right, y2 + lead, right, y2 + tangent, x2 + mid, y2 + mid)
    path.cubicTo(x2 + tangent, bottom, x2 + lead, bottom, x2, bottom)
    path.lineTo(x1, bottom)
    path.cubicTo(x1 - lead, bottom, x1 - tangent, bottom, x1 - mid, y2 + mid)
    path.cubicTo(x, y2 + tangent, x, y2 + lead, x, y2)
    path.lineTo(x, y1)
    path.cubicTo(x, y1 - lead, x, y1 - tangent, x1 - mid, y1 - mid)
    path.cubicTo(x1 - tangent, y, x1 - lead, y, x1, y)
    path.closeSubpath()
    return path
