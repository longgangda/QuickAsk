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
import zlib

SCHEMA_VERSION = 1
QREF_EXTENSION = ".qref"
BOARD_JSON_NAME = "board.json"
SUPPORTED_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
MAX_BOARD_JSON_BYTES = 8 * 1024 * 1024
MAX_SINGLE_ASSET_BYTES = 64 * 1024 * 1024
MAX_TOTAL_ASSETS_BYTES = 512 * 1024 * 1024


def _require_finite_float(val: Any, field_name: str) -> float:
    """将数值转为有限浮点数，拒绝 NaN/Infinity 及非数值类型。"""
    if isinstance(val, bool):
        raise ValueError(f"字段 {field_name} 不能为布尔值")
    num = float(val)
    if not math.isfinite(num):
        raise ValueError(f"字段 {field_name} 必须是有限数值：{val!r}")
    return num


def _coerce_finite_float(
    raw: Dict[str, Any],
    key: str,
    default: float,
    warnings: Optional[List[str]] = None,
) -> float:
    val = raw.get(key)
    if val is None:
        if key in raw and warnings is not None:
            warnings.append(f"字段 {key} 为空，已回退默认值 {default}")
        return default
    try:
        return _require_finite_float(val, key)
    except (TypeError, ValueError):
        if warnings is not None:
            warnings.append(f"字段 {key} 格式异常，已回退默认值 {default}")
        return default


def _coerce_int(
    raw: Dict[str, Any],
    key: str,
    default: int,
    warnings: Optional[List[str]] = None,
) -> int:
    val = raw.get(key)
    if val is None:
        if key in raw and warnings is not None:
            warnings.append(f"字段 {key} 为空，已回退默认值 {default}")
        return default
    if isinstance(val, bool):
        if warnings is not None:
            warnings.append(f"字段 {key} 格式异常，已回退默认值 {default}")
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            raise ValueError("non-finite")
        return int(val)
    except (TypeError, ValueError):
        if warnings is not None:
            warnings.append(f"字段 {key} 格式异常，已回退默认值 {default}")
        return default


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
        self.x = _require_finite_float(self.x, "x")
        self.y = _require_finite_float(self.y, "y")
        self.scale = max(0.02, min(40.0, _require_finite_float(self.scale, "scale")))
        self.rotation = _require_finite_float(self.rotation, "rotation") % 360.0
        self.flip_x = bool(self.flip_x)
        self.flip_y = bool(self.flip_y)
        self.z = _require_finite_float(self.z, "z")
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
        raw_id = raw.get("item_id")
        raw_asset = raw.get("asset_name")
        if raw_id is None or raw_asset is None:
            raise ValueError("图元配置缺少 item_id 或 asset_name")
        raw_x = raw.get("x")
        raw_y = raw.get("y")
        raw_scale = raw.get("scale")
        raw_rot = raw.get("rotation")
        raw_z = raw.get("z")
        raw_nw = raw.get("natural_width")
        raw_nh = raw.get("natural_height")
        return cls(
            item_id=str(raw_id),
            asset_name=str(raw_asset),
            x=0.0 if raw_x is None else _require_finite_float(raw_x, "x"),
            y=0.0 if raw_y is None else _require_finite_float(raw_y, "y"),
            scale=1.0 if raw_scale is None else _require_finite_float(raw_scale, "scale"),
            rotation=0.0 if raw_rot is None else _require_finite_float(raw_rot, "rotation"),
            flip_x=bool(raw.get("flip_x", False)),
            flip_y=bool(raw.get("flip_y", False)),
            z=0.0 if raw_z is None else _require_finite_float(raw_z, "z"),
            natural_width=0 if raw_nw is None else int(_require_finite_float(raw_nw, "natural_width")),
            natural_height=0 if raw_nh is None else int(_require_finite_float(raw_nh, "natural_height")),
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
        self.view_center_x = _require_finite_float(self.view_center_x, "view_center_x")
        self.view_center_y = _require_finite_float(self.view_center_y, "view_center_y")
        self.view_zoom = max(0.05, min(16.0, _require_finite_float(self.view_zoom, "view_zoom")))
        self.window_opacity = max(0.2, min(1.0, _require_finite_float(self.window_opacity, "window_opacity")))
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
                vals = [int(_require_finite_float(v, "window_geometry")) for v in raw_geo]
                geo = (vals[0], vals[1], vals[2], vals[3])
            except (TypeError, ValueError):
                warnings.append("窗口几何记录格式异常，已回退默认尺寸")

        parsed_items: List[RefImageItem] = []
        raw_items = raw.get("items", [])
        if raw_items is None:
            raw_items = []
            warnings.append("board.json 中的 items 为空，已按空画板加载")
        elif not isinstance(raw_items, list):
            raise ValueError("board.json 中的 items 必须是数组")
        for idx, entry in enumerate(raw_items):
            try:
                parsed_items.append(RefImageItem.from_dict(entry))
            except (TypeError, ValueError) as exc:
                warnings.append(f"已跳过无效图元 #{idx + 1}：{exc}")

        raw_top = raw.get("always_on_top", True)
        always_on_top = True if raw_top is None else bool(raw_top)

        doc = cls(
            schema_version=_coerce_int(raw, "schema_version", SCHEMA_VERSION, warnings),
            view_center_x=_coerce_finite_float(raw, "view_center_x", 0.0, warnings),
            view_center_y=_coerce_finite_float(raw, "view_center_y", 0.0, warnings),
            view_zoom=_coerce_finite_float(raw, "view_zoom", 1.0, warnings),
            window_geometry=geo,
            window_opacity=_coerce_finite_float(raw, "window_opacity", 1.0, warnings),
            always_on_top=always_on_top,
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

    manifest_bytes = json.dumps(doc.to_dict(), ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")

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
            manifest_info = zf.getinfo(BOARD_JSON_NAME)
            if manifest_info.file_size > MAX_BOARD_JSON_BYTES:
                raise ValueError("画板清单 board.json 体积超出安全上限")
            with zf.open(BOARD_JSON_NAME, "r") as mfp:
                manifest_raw = mfp.read(MAX_BOARD_JSON_BYTES + 1)
            if len(manifest_raw) > MAX_BOARD_JSON_BYTES:
                raise ValueError("画板清单 board.json 解压体积超出安全上限")
            raw_json = json.loads(manifest_raw.decode("utf-8"))
        except ValueError:
            raise
        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            zipfile.BadZipFile,
            zlib.error,
            OSError,
            EOFError,
            RuntimeError,
        ) as exc:
            raise ValueError(f"画板清单 board.json 解析失败：{exc}") from exc

        doc, warnings = RefBoardDocument.from_dict(raw_json)
        valid_items: List[RefImageItem] = []
        blobs: Dict[str, bytes] = {}
        total_asset_bytes = 0
        for item in doc.items:
            try:
                asset_key = normalize_asset_name(item.asset_name)
            except ValueError as exc:
                warnings.append(str(exc))
                continue
            if asset_key not in names:
                warnings.append(f"缺少图片资源 {asset_key}，已跳过图元 {item.item_id}")
                continue
            if asset_key in blobs:
                valid_items.append(item)
                continue
            try:
                info = zf.getinfo(asset_key)
                if info.file_size > MAX_SINGLE_ASSET_BYTES:
                    warnings.append(f"图片资源过大 {asset_key}，已跳过图元 {item.item_id}")
                    continue
                with zf.open(asset_key, "r") as afp:
                    data = afp.read(MAX_SINGLE_ASSET_BYTES + 1)
            except (zipfile.BadZipFile, zlib.error, OSError, EOFError, RuntimeError) as exc:
                warnings.append(f"图片资源已损坏 {asset_key}（{exc}），已跳过图元 {item.item_id}")
                continue
            if not data:
                warnings.append(f"图片资源为空 {asset_key}，已跳过图元 {item.item_id}")
                continue
            if len(data) > MAX_SINGLE_ASSET_BYTES:
                warnings.append(f"图片资源解压后超出安全上限 {asset_key}，已跳过图元 {item.item_id}")
                continue
            if total_asset_bytes + len(data) > MAX_TOTAL_ASSETS_BYTES:
                warnings.append(f"画板总资源体积超出安全上限，已跳过图元 {item.item_id}")
                continue
            total_asset_bytes += len(data)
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

    # 枚举合理列数，挑选整体外接框最贴近 16:10 宽屏画板且留白浪费最少的紧凑行列排布
    # （例如 2 张横图优先并排、4 张图严格 2×2、6 张图 3×2，彻底避免 1+2+1 这类参差单张行）
    target_ratio = 1.5
    max_cols = min(n, max(2, int(math.ceil(math.sqrt(n * 2.2))) + 1))
    best_rows: List[List[Tuple[int, float, float]]] = []
    best_score = float("inf")

    for cols in range(1, max_cols + 1):
        cand_rows: List[List[Tuple[int, float, float]]] = []
        for start in range(0, n, cols):
            chunk = [(idx, norm_sizes[idx][0], norm_sizes[idx][1]) for idx in range(start, min(n, start + cols))]
            cand_rows.append(chunk)
        r_ws = [sum(w for _, w, _ in r) + gap * max(0, len(r) - 1) for r in cand_rows]
        r_hs = [max(h for _, _, h in r) for r in cand_rows]
        tw = max(r_ws)
        th = sum(r_hs) + gap * max(0, len(cand_rows) - 1)
        ratio = tw / max(1.0, th)
        ratio_cost = abs(math.log(max(0.05, ratio / target_ratio)))
        used_area = sum(w * h for w, h in norm_sizes)
        waste_ratio = max(0.0, (tw * th - used_area) / max(1.0, tw * th))
        score = ratio_cost + waste_ratio * 0.85
        if score < best_score:
            best_score = score
            best_rows = cand_rows

    rows = best_rows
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
