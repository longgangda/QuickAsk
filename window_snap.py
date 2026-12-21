
import sys
from typing import Iterable, List, Optional, Tuple
from PyQt6.QtCore import QPoint, QRect

# 智能窗口识别常量
DRAG_THRESHOLD = 6
_MIN_DETECT_WINDOW_PX = 24
_EXCLUDED_WIN32_CLASSES = frozenset(
    {
        "Progman",                  # 桌面管理器底层（走桌面全屏兜底）
        "WorkerW",                  # 壁纸/图标宿主层（走桌面全屏兜底）
        "SysShadow",                # 系统阴影层
        "tooltips_class32",         # 系统气泡提示
        "EdgeUiInputTopWndClass",   # Win 系统边缘输入代理
        "ForegroundStaging",        # 切换过渡占位窗
        "DummyDWMListenerWindow",   # DWM 监听占位窗
        "Internet Explorer_Hidden",
    }
)


def map_physical_rect_to_logical(
    win_phys: Tuple[int, int, int, int],
    monitor_phys: Tuple[int, int, int, int],
    overlay_size: Tuple[int, int],
) -> Optional[QRect]:
    """
    将 Win32 物理坐标系下的窗口矩形 (left, top, right, bottom)
    裁剪到目标显示器物理区域 monitor_phys 内，并映射到 overlay 局部逻辑 QRect。

    使用 overlay_size / monitor_phys_size 比例映射，兼容多屏异 DPI 与分数缩放（125%/150%/175%），
    并与 compute_physical_crop_rect 保持一致，避免 1px 舍入偏移。
    """
    wx0, wy0, wx1, wy1 = win_phys
    mx0, my0, mx1, my1 = monitor_phys
    ow, oh = int(overlay_size[0]), int(overlay_size[1])
    mon_w = mx1 - mx0
    mon_h = my1 - my0
    if ow <= 0 or oh <= 0 or mon_w <= 0 or mon_h <= 0:
        return None

    # 1. 在物理坐标系下裁剪到当前目标屏幕（同时处理最大化溢出 -8px 与跨屏窗口）
    ix0 = max(wx0, mx0)
    iy0 = max(wy0, my0)
    ix1 = min(wx1, mx1)
    iy1 = min(wy1, my1)
    if ix1 <= ix0 or iy1 <= iy0:
        return None

    # 2. 按物理->逻辑比例换算到 [0, ow] x [0, oh]
    sx = ow / float(mon_w)
    sy = oh / float(mon_h)
    lx0 = max(0, min(ow, int(round((ix0 - mx0) * sx))))
    ly0 = max(0, min(oh, int(round((iy0 - my0) * sy))))
    lx1 = max(0, min(ow, int(round((ix1 - mx0) * sx))))
    ly1 = max(0, min(oh, int(round((iy1 - my0) * sy))))

    w = lx1 - lx0
    h = ly1 - ly0
    if w < _MIN_DETECT_WINDOW_PX or h < _MIN_DETECT_WINDOW_PX:
        return None

    rect = QRect(lx0, ly0, w, h).intersected(QRect(0, 0, ow, oh))
    if not rect.isValid() or rect.width() < _MIN_DETECT_WINDOW_PX or rect.height() < _MIN_DETECT_WINDOW_PX:
        return None
    return rect


def pick_hover_target_rect(
    pos: QPoint,
    window_rects: Iterable[QRect],
    full_rect: QRect,
) -> Tuple[QRect, bool]:
    """
    根据鼠标局部逻辑坐标 pos，按 Z-order 从上到下匹配窗口快照。
    返回 (命中矩形, 是否为桌面全屏兜底)。
    """
    if not full_rect.isValid() or full_rect.width() < 2 or full_rect.height() < 2:
        return QRect(), False

    for rect in window_rects:
        if rect.isValid() and rect.contains(pos):
            return QRect(rect), False

    return QRect(full_rect), True


def snapshot_windows_on_screen(
    screen_name: str,
    overlay_size: Tuple[int, int],
    *,
    exclude_hwnd: int = 0,
) -> List[QRect]:
    """
    采集当前目标屏幕上的可见顶层窗口快照（按 Z-order 从顶到底排列），
    返回换算到 overlay 局部逻辑坐标系的 QRect 列表。
    非 Windows 平台或 API 异常时返回空列表（调用方自动回退为桌面全屏兜底）。
    """
    if sys.platform != "win32":
        return []

    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return []

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    try:
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    except OSError:
        dwmapi = None

    # Win32 常量
    GWL_EXSTYLE = -20
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_LAYERED = 0x00080000
    WS_EX_NOACTIVATE = 0x08000000
    LWA_ALPHA = 0x00000002
    MONITOR_DEFAULTTONEAREST = 0x00000002
    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    DWMWA_CLOAKED = 14

    class _MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", wintypes.WCHAR * 32),
        ]

    # 显式声明 64 位安全签名，防止 HWND/HMONITOR 截断
    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )
    WNDENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HWND,
        wintypes.LPARAM,
    )

    user32.EnumDisplayMonitors.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        MONITORENUMPROC,
        wintypes.LPARAM,
    ]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL

    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL

    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL

    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR

    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL

    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL

    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL

    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL

    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int

    user32.GetLayeredWindowAttributes.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.COLORREF),
        ctypes.POINTER(wintypes.BYTE),
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetLayeredWindowAttributes.restype = wintypes.BOOL

    get_window_long_ptr = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    get_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int]
    get_window_long_ptr.restype = ctypes.c_ssize_t

    if dwmapi is not None:
        dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long  # HRESULT

    # 1. 解析目标屏幕在 Win32 物理坐标系下的 rcMonitor
    monitor_phys: Optional[Tuple[int, int, int, int]] = None
    target_device = (screen_name or "").strip()

    if target_device:
        def _enum_mon_cb(hmon, _hdc, _lprect, _lparam):
            nonlocal monitor_phys
            try:
                mi = _MONITORINFOEXW()
                mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    if mi.szDevice.lower() == target_device.lower():
                        rc = mi.rcMonitor
                        monitor_phys = (rc.left, rc.top, rc.right, rc.bottom)
                        return False  # 找到后停止枚举
            except Exception:
                pass
            return True

        cb_mon = MONITORENUMPROC(_enum_mon_cb)
        user32.EnumDisplayMonitors(None, None, cb_mon, 0)

    if monitor_phys is None:
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
            if hmon:
                mi = _MONITORINFOEXW()
                mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    rc = mi.rcMonitor
                    monitor_phys = (rc.left, rc.top, rc.right, rc.bottom)

    if monitor_phys is None:
        return []

    # 2. 按 Z-order 枚举可见顶层窗口
    results: List[QRect] = []
    class_buf = ctypes.create_unicode_buffer(256)

    def _get_window_phys_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
        rc = wintypes.RECT()
        if dwmapi is not None:
            hr = dwmapi.DwmGetWindowAttribute(
                hwnd,
                DWMWA_EXTENDED_FRAME_BOUNDS,
                ctypes.byref(rc),
                ctypes.sizeof(rc),
            )
            if hr == 0 and rc.right > rc.left and rc.bottom > rc.top:
                return (rc.left, rc.top, rc.right, rc.bottom)
        if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            if rc.right > rc.left and rc.bottom > rc.top:
                return (rc.left, rc.top, rc.right, rc.bottom)
        return None

    def _is_cloaked(hwnd: int) -> bool:
        if dwmapi is None:
            return False
        cloaked = wintypes.DWORD(0)
        hr = dwmapi.DwmGetWindowAttribute(
            hwnd,
            DWMWA_CLOAKED,
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and cloaked.value != 0

    def _enum_win_cb(hwnd, _lparam):
        try:
            hwnd_int = int(hwnd)
            if exclude_hwnd and hwnd_int == exclude_hwnd:
                return True
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            if _is_cloaked(hwnd_int):
                return True

            ex_style = int(get_window_long_ptr(hwnd, GWL_EXSTYLE))
            # 过滤鼠标穿透的透明覆盖层/桌面水印
            if (ex_style & WS_EX_TRANSPARENT) and (ex_style & (WS_EX_LAYERED | WS_EX_NOACTIVATE)):
                return True
            # 过滤 alpha == 0 的全透明分层幽灵窗
            if ex_style & WS_EX_LAYERED:
                key = wintypes.COLORREF(0)
                alpha = wintypes.BYTE(255)
                flags = wintypes.DWORD(0)
                if user32.GetLayeredWindowAttributes(
                    hwnd, ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags)
                ):
                    if (flags.value & LWA_ALPHA) and alpha.value == 0:
                        return True

            cls_len = user32.GetClassNameW(hwnd, class_buf, 256)
            cls_name = class_buf.value[:cls_len] if cls_len > 0 else ""
            if cls_name in _EXCLUDED_WIN32_CLASSES:
                return True

            phys_rect = _get_window_phys_rect(hwnd_int)
            if phys_rect is None:
                return True

            logical_rect = map_physical_rect_to_logical(phys_rect, monitor_phys, overlay_size)
            if logical_rect is not None:
                results.append(logical_rect)
        except Exception:
            # 绝对不允许 Python 异常穿透 ctypes 回调边界
            pass
        return True

    cb_win = WNDENUMPROC(_enum_win_cb)
    user32.EnumWindows(cb_win, 0)
    return results
