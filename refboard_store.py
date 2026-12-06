# -*- coding: utf-8 -*-
"""QuickAsk 参考图画板自包含工程存储（.qref）与自动排版算法模块。

特点：
- 零第三方依赖，纯 Python 标准库（zipfile + json）；
- `.qref` 本质为自包含 ZIP 容器，内含 `board.json` 与 `images/*` 原始图片字节，
  原图删除或迁移位置后仍可完整打开；
- 原子写入（临时文件 + os.replace）防止保存中断导致文件损坏；
- 严格校验 ZIP 内路径，防范路径遍历与损坏项。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path, PurePosixPath
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple
import uuid
import zipfile

SCHEMA_VERSION = 1
QREF_EXTENSION = ".qref"
BOARD_JSON_NAME = "board.json"
SUPPORTED_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")


def new_item_id() -> str:
    """生成短唯一图元 ID。"""
    return uuid.uuid4().hex[:12]


def resolve_autosave_path(config_path: Path) -> Path:
    """返回当前配置目录旁的参考图画板自动记忆路径。"""
    return Path(config_path).resolve().parent / "refboard" / f"autosave{QREF_EXTENSION}"


def detect_image_extension(data: bytes, fallback_ext: str = ".png") -> str:
    """根据文件头魔数识别图片后缀，保留原始编码格式避免重复压缩损耗。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data.startswith(b"BM"):
        return ".bmp"
    ext = (fallback_ext or ".png").strip().lower()
    if ext == ".jpeg":
        return ".jpg"
    return ext if ext in SUPPORTED_IMAGE_SUFFIXES else ".png"


def normalize_asset_name(raw_name: str) -> str:
    """将资源路径严格规范为 `images/<filename>`，阻止路径遍历和绝对路径。"""
    text = str(raw_name or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or ":" in text:
        raise ValueError(f"非法画板资源路径：{raw_name!r}")
    pure = PurePosixPath(text)
    parts = pure.parts
    if len(parts) != 2 or parts[0] != "images":
        raise ValueError(f"画板资源必须位于 images/ 目录下：{raw_name!r}")
    filename = parts[1]
    if filename in ("", ".", "..") or "/" in filename:
        raise ValueError(f"非法画板资源文件名：{raw_name!r}")
    return f"images/{filename}"


@dataclass
class RefImageItem:
    """参考图画板中的单张图片图元数据模型。"""

    item_id: str
    asset_name: str
    x: float = 0.0
    y: float = 0.0
    scale: float = 1.0
    rotation: float = 0.0
    flip_x: bool = False
    flip_y: bool = False
    z: float = 0.0
    natural_width: int = 0
    natural_height: int = 0

    def __post_init__(self) -> None:
        self.item_id = str(self.item_id or "").strip()
        if not self.item_id:
            raise ValueError("RefImageItem 缺少必需字段 item_id")
        self.asset_name = normalize_asset_name(self.asset_name)
        self.x = float(self.x)
        self.y = float(self.y)
        self.scale = max(0.02, min(40.0, float(self.scale)))
        self.rotation = float(self.rotation) % 360.0
        self.flip_x = bool(self.flip_x)
        self.flip_y = bool(self.flip_y)
        self.z = float(self.z)
        self.natural_width = max(0, int(self.natural_width))
        self.natural_height = max(0, int(self.natural_height))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "item_id": self.item_id,
            "asset_name": self.asset_name,
            "x": round(self.x, 3),
            "y": round(self.y, 3),
            "scale": round(self.scale, 6),
            "rotation": round(self.rotation, 3),
            "flip_x": self.flip_x,
            "flip_y": self.flip_y,
            "z": round(self.z, 3),
            "natural_width": self.natural_width,
            "natural_height": self.natural_height,
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "RefImageItem":
        if not isinstance(raw, dict):
            raise ValueError("图元配置必须是字典")
        if "item_id" not in raw or "asset_name" not in raw:
            raise ValueError("图元配置缺少 item_id 或 asset_name")
        return cls(
            item_id=str(raw["item_id"]),
            asset_name=str(raw["asset_name"]),
            x=float(raw.get("x", 0.0)),
            y=float(raw.get("y", 0.0)),
            scale=float(raw.get("scale", 1.0)),
            rotation=float(raw.get("rotation", 0.0)),
            flip_x=bool(raw.get("flip_x", False)),
            flip_y=bool(raw.get("flip_y", False)),
            z=float(raw.get("z", 0.0)),
            natural_width=int(raw.get("natural_width", 0)),
            natural_height=int(raw.get("natural_height", 0)),
        )


@dataclass
class RefBoardDocument:
    """参考图画板完整文档状态（视角 + 窗口状态 + 全部图元）。"""

    schema_version: int = SCHEMA_VERSION
    view_center_x: float = 0.0
    view_center_y: float = 0.0
    view_zoom: float = 1.0
    window_geometry: Optional[Tuple[int, int, int, int]] = None
    window_opacity: float = 1.0
    always_on_top: bool = True
    items: List[RefImageItem] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.schema_version = int(self.schema_version)
        self.view_center_x = float(self.view_center_x)
        self.view_center_y = float(self.view_center_y)
        self.view_zoom = max(0.05, min(16.0, float(self.view_zoom)))
        self.window_opacity = max(0.2, min(1.0, float(self.window_opacity)))
        self.always_on_top = bool(self.always_on_top)
        if self.window_geometry is not None:
            gx, gy, gw, gh = self.window_geometry
            self.window_geometry = (int(gx), int(gy), max(280, int(gw)), max(200, int(gh)))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "view_center_x": round(self.view_center_x, 3),
            "view_center_y": round(self.view_center_y, 3),
            "view_zoom": round(self.view_zoom, 6),
            "window_geometry": list(self.window_geometry) if self.window_geometry is not None else None,
            "window_opacity": round(self.window_opacity, 3),
            "always_on_top": self.always_on_top,
            "items": [item.to_dict() for item in self.items],
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> Tuple["RefBoardDocument", List[str]]:
        if not isinstance(raw, dict):
            raise ValueError("画板清单 board.json 必须是 JSON 对象")
        warnings: List[str] = []
        raw_geo = raw.get("window_geometry")
        geo: Optional[Tuple[int, int, int, int]] = None
        if isinstance(raw_geo, list) and len(raw_geo) == 4:
            try:
                geo = (int(raw_geo[0]), int(raw_geo[1]), int(raw_geo[2]), int(raw_geo[3]))
            except (TypeError, ValueError):
                warnings.append("窗口几何记录格式异常，已回退默认尺寸")

        parsed_items: List[RefImageItem] = []
        raw_items = raw.get("items", [])
        if not isinstance(raw_items, list):
            raise ValueError("board.json 中的 items 必须是数组")
        for idx, entry in enumerate(raw_items):
            try:
                parsed_items.append(RefImageItem.from_dict(entry))
            except (TypeError, ValueError) as exc:
                warnings.append(f"已跳过无效图元 #{idx + 1}：{exc}")

        doc = cls(
            schema_version=int(raw.get("schema_version", SCHEMA_VERSION)),
            view_center_x=float(raw.get("view_center_x", 0.0)),
            view_center_y=float(raw.get("view_center_y", 0.0)),
            view_zoom=float(raw.get("view_zoom", 1.0)),
            window_geometry=geo,
            window_opacity=float(raw.get("window_opacity", 1.0)),
            always_on_top=bool(raw.get("always_on_top", True)),
            items=parsed_items,
        )
        return doc, warnings


def save_qref(
    path: Path,
    doc: RefBoardDocument,
    image_bytes: Dict[str, bytes],
) -> Path:
    """将参考图画板原子写入自包含 `.qref`（ZIP）文件。"""
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    # 先校验所有图元引用的图片字节完整存在
    validated_assets: Dict[str, bytes] = {}
    for item in doc.items:
        asset_key = normalize_asset_name(item.asset_name)
        blob = image_bytes.get(asset_key)
        if not blob:
            raise ValueError(f"图元 {item.item_id} 缺少对应的图片数据：{asset_key}")
        validated_assets[asset_key] = blob

    manifest_bytes = json.dumps(doc.to_dict(), ensure_ascii=False, indent=2).encode("utf-8")

    fd, tmp_name = tempfile.mkstemp(prefix=".qref_", suffix=".tmp", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with zipfile.ZipFile(tmp_path, mode="w") as zf:
            zf.writestr(BOARD_JSON_NAME, manifest_bytes, compress_type=zipfile.ZIP_DEFLATED)
            for asset_key, blob in validated_assets.items():
                # 常见图片格式本身已压缩，直接 ZIP_STORED 零额外耗时且无损
                zf.writestr(asset_key, blob, compress_type=zipfile.ZIP_STORED)
        os.replace(str(tmp_path), str(target))
        return target
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_qref(path: Path) -> Tuple[RefBoardDocument, Dict[str, bytes], List[str]]:
    """读取自包含 `.qref` 文件，返回 `(文档模型, 图片字节映射, 警告列表)`。"""
    source = Path(path).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"画板文件不存在：{source}")

    try:
        zf_ctx = zipfile.ZipFile(source, mode="r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"画板文件格式已损坏：{exc}") from exc

    with zf_ctx as zf:
        names = set(zf.namelist())
        if BOARD_JSON_NAME not in names:
            raise ValueError("画板文件缺少 board.json 清单")
        try:
            raw_json = json.loads(zf.read(BOARD_JSON_NAME).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"画板清单 board.json 解析失败：{exc}") from exc

        doc, warnings = RefBoardDocument.from_dict(raw_json)
        valid_items: List[RefImageItem] = []
        blobs: Dict[str, bytes] = {}
        for item in doc.items:
            try:
                asset_key = normalize_asset_name(item.asset_name)
            except ValueError as exc:
                warnings.append(str(exc))
                continue
            if asset_key not in names:
                warnings.append(f"缺少图片资源 {asset_key}，已跳过图元 {item.item_id}")
                continue
            data = zf.read(asset_key)
            if not data:
                warnings.append(f"图片资源为空 {asset_key}，已跳过图元 {item.item_id}")
                continue
            blobs[asset_key] = data
            valid_items.append(item)

        doc.items = valid_items
        return doc, blobs, warnings


def compute_pack_grid_layout(
    sizes: Sequence[Tuple[float, float]],
    spacing: float = 24.0,
    origin: Tuple[float, float] = (0.0, 0.0),
) -> List[Tuple[float, float]]:
    """将多张不同尺寸的图片自动整理为紧凑、无重叠且围绕 origin 居中的行列网格。

    参数：
    - sizes: 每张图片当前显示外接框宽高 `(width, height)` 序列
    - spacing: 图片之间的最小安全间距（场景坐标像素）
    - origin: 整理后整体包围盒的中心坐标 `(cx, cy)`

    返回：
    - 与输入一一对应的每张图左上角 `(x, y)` 列表
    """
    n = len(sizes)
    if n == 0:
        return []
    gap = max(0.0, float(spacing))
    norm_sizes = [(max(1.0, float(w)), max(1.0, float(h))) for w, h in sizes]
    if n == 1:
        w0, h0 = norm_sizes[0]
        return [(origin[0] - w0 * 0.5, origin[1] - h0 * 0.5)]

    # 以总面积估算接近 4:3 ~ 16:10 视觉比例的目标行宽，避免超长单行或过窄单列
    total_area = sum((w + gap) * (h + gap) for w, h in norm_sizes)
    max_w = max(w for w, _ in norm_sizes)
    target_row_w = max(max_w, math.sqrt(total_area * 1.35))

    rows: List[List[Tuple[int, float, float]]] = []
    cur_row: List[Tuple[int, float, float]] = []
    cur_w = 0.0

    for idx, (w, h) in enumerate(norm_sizes):
        projected = w if not cur_row else cur_w + gap + w
        if cur_row and projected > target_row_w:
            rows.append(cur_row)
            cur_row = [(idx, w, h)]
            cur_w = w
        else:
            cur_row.append((idx, w, h))
            cur_w = projected
    if cur_row:
        rows.append(cur_row)

    row_widths: List[float] = []
    row_heights: List[float] = []
    for row in rows:
        rw = sum(w for _, w, _ in row) + gap * max(0, len(row) - 1)
        rh = max(h for _, _, h in row)
        row_widths.append(rw)
        row_heights.append(rh)

    total_w = max(row_widths)
    total_h = sum(row_heights) + gap * max(0, len(rows) - 1)

    start_x = origin[0] - total_w * 0.5
    start_y = origin[1] - total_h * 0.5

    positions: List[Tuple[float, float]] = [(0.0, 0.0)] * n
    y = start_y
    for row, rh in zip(rows, row_heights):
        x = start_x
        for idx, w, h in row:
            # 行内按垂直中线对齐，视觉节奏更平衡
            item_y = y + (rh - h) * 0.5
            positions[idx] = (x, item_y)
            x += w + gap
        y += rh + gap

    return positions
