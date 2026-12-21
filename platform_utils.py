# -*- coding: utf-8 -*-
"""
QuickAsk 跨平台系统适配层与安全凭据存储（Windows / macOS / Linux）：
- 用户配置目录定位（兼容只读安装目录如 Program Files 与便携模式）；
- 跨平台打开文件与文件夹；
- 原生无闪烁窗口置顶；
- 可选系统钥匙串（keyring）安全读写 API Key（未安装 keyring 时自动优雅降级）。
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import plistlib
import re
import shlex
import subprocess
import sys
import time
from typing import List, Optional, Tuple

KEYRING_SERVICE = "QuickAsk"


def get_user_config_dir() -> Path:
    """返回符合各操作系统规范的用户配置目录。"""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "QuickAsk"
        return Path.home() / "AppData" / "Roaming" / "QuickAsk"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "QuickAsk"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "quickask"
    return Path.home() / ".config" / "quickask"


def _is_dir_writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".qa_write_probe_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def resolve_default_config_path(base_dir: Path) -> Path:
    """
    统一选择默认 config.json 路径（面向所有用户电脑通用）：
    1. 仅当程序目录显式放置 portable.flag / .portable 标记且目录可写时，启用便携模式（使用同目录 config.json）；
    2. 其他情况统一使用系统标准用户配置目录（Windows 为 %APPDATA%\\QuickAsk\\config.json），
       彻底避免升级覆盖、源码/打包目录并存或开机自启导致的双配置分裂；
    3. 极端环境下若用户配置目录不可写，回退至可写的程序目录。
    """
    base = Path(base_dir).resolve()
    portable = base / "config.json"
    is_portable_mode = (base / "portable.flag").exists() or (base / ".portable").exists()
    if is_portable_mode and _is_dir_writable(base):
        return portable

    user_dir = get_user_config_dir()
    if _is_dir_writable(user_dir):
        return user_dir / "config.json"

    base_lower = str(base).lower()
    in_program_files = os.name == "nt" and ("\\program files" in base_lower)
    if not in_program_files and _is_dir_writable(base):
        return portable

    try:
        user_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return user_dir / "config.json"


def migrate_legacy_config_if_needed(
    target_path: Path,
    legacy_candidates: list[Path],
) -> Optional[Path]:
    """
    当标准路径尚无 config.json 时，从旧版同目录候选路径自动无感迁移（保留原文件不删除）。
    优先迁移含已配置模型或通道的合法 JSON；若均合法则按候选顺序取首个。
    返回成功迁移的源文件路径，未发生迁移返回 None。
    """
    import json

    target = Path(target_path).resolve()
    if target.exists():
        return None

    best_path: Optional[Path] = None
    best_score = -1
    best_raw = ""
    seen: set[str] = set()

    for cand in legacy_candidates:
        try:
            cp = Path(cand).resolve()
        except OSError:
            continue
        key = os.path.normcase(str(cp))
        if key in seen or key == os.path.normcase(str(target)):
            continue
        seen.add(key)
        if not cp.is_file():
            continue
        try:
            raw = cp.read_text(encoding="utf-8")
            parsed = json.loads(raw)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(parsed, dict):
            continue
        if not all(k in parsed for k in ("hotkeys", "capture", "ui")):
            continue

        score = 0
        if isinstance(parsed.get("models"), list) and len(parsed["models"]) > 0:
            score += 4 + min(len(parsed["models"]), 10)
        if isinstance(parsed.get("providers"), dict) and len(parsed["providers"]) > 0:
            score += 3 + min(len(parsed["providers"]), 10)
        if isinstance(parsed.get("agy"), dict) and parsed["agy"].get("models"):
            score += 2
        if str(parsed.get("default_model") or "").strip():
            score += 1

        if score > best_score:
            best_score = score
            best_path = cp
            best_raw = raw

    if best_path is None:
        return None

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.parent / f".{target.name}.migrate.{os.getpid()}"
        tmp.write_text(best_raw, encoding="utf-8")
        os.replace(str(tmp), str(target))
        return best_path
    except OSError:
        return None


def open_path_in_shell(path: Path) -> None:
    """跨平台在系统文件管理器中打开目录或使用默认程序打开文件。"""
    target = str(Path(path).resolve())
    if os.name == "nt":
        os.startfile(target)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


def open_text_file(path: Path) -> None:
    """跨平台打开文本配置文件。"""
    target = str(Path(path).resolve())
    try:
        open_path_in_shell(Path(target))
    except OSError:
        if os.name == "nt":
            subprocess.Popen(["notepad.exe", target])
        else:
            raise


_WIN32_USER32 = None


def _get_win32_user32():
    """返回已声明 64 位安全签名的 user32 句柄，避免 64 位 Python 下 HWND/-1 被截断导致 ERROR_INVALID_WINDOW_HANDLE。"""
    global _WIN32_USER32
    if os.name != "nt":
        return None
    if _WIN32_USER32 is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.c_int
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_int
        user32.AllowSetForegroundWindow.argtypes = [ctypes.c_uint32]
        user32.AllowSetForegroundWindow.restype = ctypes.c_int
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.IsChild.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.IsChild.restype = ctypes.c_int
        user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.GetWindow.restype = ctypes.c_void_p
        user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        user32.SetWindowDisplayAffinity.restype = ctypes.c_int
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        _WIN32_USER32 = user32
    return _WIN32_USER32


def set_window_display_affinity_native(hwnd: int, affinity: int) -> bool:
    """Windows 下 64 位安全调用 SetWindowDisplayAffinity（避免 64 位 HWND 溢出）。"""
    user32 = _get_win32_user32()
    if user32 is None or not hwnd:
        return False
    try:
        return bool(user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(hwnd)), ctypes.c_uint32(int(affinity))))
    except Exception:
        return False


def is_primary_mouse_button_down() -> bool:
    """Windows 下检测逻辑主鼠标按键（兼容系统交换左右键 SM_SWAPBUTTON）是否处于按下态。"""
    user32 = _get_win32_user32()
    if user32 is None:
        return False
    try:
        SM_SWAPBUTTON = 23
        VK_LBUTTON = 0x01
        VK_RBUTTON = 0x02
        vk = VK_RBUTTON if user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


def is_foreground_taskbar_native() -> bool:
    """判断当前系统前景窗口是否为 Windows 任务栏或托盘溢出区（用于托盘单击切换显隐防抢焦）。"""
    user32 = _get_win32_user32()
    if user32 is None:
        return False
    try:
        fg = int(user32.GetForegroundWindow() or 0)
        if not fg:
            return False
        buf = ctypes.create_unicode_buffer(128)
        if user32.GetClassNameW(ctypes.c_void_p(fg), buf, 128) <= 0:
            return False
        return buf.value in (
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd",
            "NotifyIconOverflowWindow",
            "TopLevelWindowForOverflowXamlIsland",
        )
    except Exception:
        return False


def get_foreground_hwnd_native() -> int:
    """Windows 下返回当前系统前景窗口句柄（64 位安全）；其他平台返回 0。"""
    user32 = _get_win32_user32()
    if user32 is None:
        return 0
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def is_window_or_owned_foreground(widget) -> bool:
    """判断系统当前前景窗口是否为 widget 自身、其子窗口（如 WebEngine 渲染窗）或其任意层级拥有的弹窗。"""
    user32 = _get_win32_user32()
    if user32 is None:
        return bool(widget.isActiveWindow())
    try:
        fg = int(user32.GetForegroundWindow() or 0)
        if not fg:
            return False
        self_hwnd = int(widget.winId())
        GW_OWNER = 4
        cur = fg
        seen = set()
        for _ in range(8):
            if not cur or cur in seen:
                break
            seen.add(cur)
            if cur == self_hwnd:
                return True
            if user32.IsChild(ctypes.c_void_p(self_hwnd), ctypes.c_void_p(cur)):
                return True
            cur = int(user32.GetWindow(ctypes.c_void_p(cur), GW_OWNER) or 0)
        return False
    except Exception:
        return bool(widget.isActiveWindow())


def set_window_topmost_native(widget, pinned: bool, *, allow_hidden: bool = False) -> bool:
    """Windows 下通过 SetWindowPos 实现零闪烁置顶切换；其他平台返回 False 交由 Qt 处理。"""
    user32 = _get_win32_user32()
    if user32 is None:
        return False
    if not allow_hidden and not widget.isVisible():
        return False
    try:
        from PyQt6.QtCore import Qt

        if allow_hidden and not widget.isVisible() and not widget.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            return False
        hwnd = int(widget.winId())
        HWND_TOPMOST = ctypes.c_void_p(-1)
        HWND_NOTOPMOST = ctypes.c_void_p(-2)
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010
        res = user32.SetWindowPos(
            ctypes.c_void_p(hwnd),
            HWND_TOPMOST if pinned else HWND_NOTOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
        return bool(res)
    except Exception:
        return False


def is_windows11_native() -> bool:
    return os.name == "nt" and sys.getwindowsversion().build >= 22000


def apply_win11_round_corners_native(widget) -> bool:
    """让 DWM 为无边框窗口裁切圆角。系统拒绝时保留不透明矩形窗口。"""
    if not is_windows11_native():
        return False
    try:
        setter = ctypes.windll.dwmapi.DwmSetWindowAttribute
        setter.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        setter.restype = ctypes.c_long
        preference = ctypes.c_int(2)  # DWMWCP_ROUND
        return setter(int(widget.winId()), 33, ctypes.byref(preference), ctypes.sizeof(preference)) == 0
    except (AttributeError, OSError):
        return False


def bring_window_to_front_native(widget, *, topmost: bool) -> bool:
    """Windows 下 64 位安全强制前置并激活窗口：topmost=True 时确保压过其他置顶窗口。"""
    user32 = _get_win32_user32()
    if user32 is None:
        return False
    try:
        hwnd_p = ctypes.c_void_p(int(widget.winId()))
        HWND_TOPMOST = ctypes.c_void_p(-1)
        HWND_NOTOPMOST = ctypes.c_void_p(-2)
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_SHOWWINDOW = 0x0040
        flags = SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
        user32.AllowSetForegroundWindow(0xFFFFFFFF)
        if topmost:
            ok = bool(user32.SetWindowPos(hwnd_p, HWND_TOPMOST, 0, 0, 0, 0, flags))
        else:
            user32.SetWindowPos(hwnd_p, HWND_TOPMOST, 0, 0, 0, 0, flags)
            ok = bool(user32.SetWindowPos(hwnd_p, HWND_NOTOPMOST, 0, 0, 0, 0, flags))
        user32.SetForegroundWindow(hwnd_p)
        return ok
    except Exception:
        return False


def is_keyring_available() -> bool:
    """检测当前环境是否安装了可用的系统钥匙串库及有效后端（keyring）。"""
    try:
        import keyring
        backend = keyring.get_keyring()
        if backend is None:
            return False
        mod = (getattr(backend.__class__, "__module__", "") or "").lower()
        name = (getattr(backend.__class__, "__name__", "") or "").lower()
        if "fail" in mod or "null" in mod or name in ("keyring", "failkeyring", "nullkeyring"):
            return False
        return True
    except Exception:
        return False


def store_secret_in_keyring(account: str, secret: str) -> Optional[str]:
    """将密钥存入系统钥匙串（Windows 凭据管理器 / macOS Keychain），成功返回 'keyring:<account>'。"""
    acc = (account or "").strip()
    val = (secret or "").strip()
    if not acc or not val:
        return None
    try:
        import keyring
        keyring.set_password(KEYRING_SERVICE, acc, val)
        return f"keyring:{acc}"
    except Exception:
        return None


def load_secret_from_keyring(ref: str) -> str:
    """从系统钥匙串读取 'keyring:<account>' 对应的密钥，失败返回空串。"""
    raw = (ref or "").strip()
    if not raw.startswith("keyring:"):
        return ""
    acc = raw[len("keyring:"):].strip()
    if not acc:
        return ""
    try:
        import keyring
        return (keyring.get_password(KEYRING_SERVICE, acc) or "").strip()
    except Exception:
        return ""


def cleanup_old_screenshots(screenshot_dir: Path, retention_days: int = 7) -> int:
    """
    清理超过 retention_days 天的 QuickAsk 历史截图与临时缓存图
    （仅匹配 quickask_*.png、paste_*.png、live_screen_*.jpg，绝不碰用户其他文件）。
    retention_days <= 0 表示关闭自动清理。返回实际删除的文件数。
    """
    try:
        days = int(retention_days)
    except (TypeError, ValueError):
        return 0
    if days <= 0:
        return 0

    root = Path(screenshot_dir).expanduser()
    if not root.exists() or not root.is_dir():
        return 0

    cutoff = time.time() - days * 86400
    removed = 0
    generated = re.compile(r"(?:(?:quickask|paste)_[0-9]{8}_[0-9]{6}_[0-9]{3}\.png|live_screen_[0-9]{8}_[0-9]{6}_[0-9]{3}\.jpg)")
    patterns = ("quickask_*.png", "paste_*.png", "live_screen_*.jpg")
    for pat in patterns:
        try:
            for fp in root.glob(pat):
                try:
                    if not generated.fullmatch(fp.name) or fp.is_symlink():
                        continue
                    if fp.is_file() and fp.stat().st_mtime < cutoff:
                        fp.unlink()
                        removed += 1
                except OSError:
                    continue
        except OSError:
            continue
    return removed


def cleanup_old_temp_files(target_dir: Path, patterns: Tuple[str, ...] = ("*.png", "*.jpg", "*.webp"), retention_days: int = 7) -> int:
    """清理指定 QuickAsk 临时缓存目录（如 pins/、refboard_exports/）中的过期文件。"""
    try:
        days = int(retention_days)
    except (TypeError, ValueError):
        return 0
    if days <= 0:
        return 0
    root = Path(target_dir).expanduser()
    if not root.exists() or not root.is_dir():
        return 0
    cutoff = time.time() - days * 86400
    removed = 0
    for pat in patterns:
        try:
            for fp in root.glob(pat):
                try:
                    if fp.is_file() and fp.stat().st_mtime < cutoff:
                        fp.unlink()
                        removed += 1
                except OSError:
                    continue
        except OSError:
            continue
    return removed


def get_app_launch_command(base_dir: Path, config_path: Optional[Path] = None) -> str:
    """生成用于 Windows 开机自启的无黑框启动命令（兼容 .exe 与源码模式；非默认配置路径自动附带 --config）。"""
    config_arg = ""
    if config_path is not None:
        try:
            resolved_cfg = Path(config_path).resolve()
            default_cfg = resolve_default_config_path(base_dir).resolve()
            if os.path.normcase(str(resolved_cfg)) != os.path.normcase(str(default_cfg)):
                config_arg = f' --config "{resolved_cfg}"'
        except OSError:
            config_arg = f' --config "{config_path}"'

    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return f'"{exe}"{config_arg} --silent'
    py_exe = Path(sys.executable).resolve()
    pyw = py_exe.with_name("pythonw.exe")
    runner = pyw if pyw.exists() else py_exe
    entry = Path(base_dir).resolve() / "quickask.pyw"
    if not entry.exists():
        entry = Path(base_dir).resolve() / "app.py"
    return f'"{runner}" "{entry}"{config_arg} --silent'


def _slugify_app_name(app_name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (app_name or "QuickAsk").strip()).strip("-")
    return (cleaned or "quickask").lower()


def _macos_launch_agent_path(app_name: str = "QuickAsk", *, home_dir: Optional[Path] = None) -> Path:
    home = Path(home_dir) if home_dir is not None else Path.home()
    slug = _slugify_app_name(app_name)
    return home / "Library" / "LaunchAgents" / f"io.quickask.{slug}.plist"


def _linux_autostart_path(app_name: str = "QuickAsk", *, home_dir: Optional[Path] = None) -> Path:
    home = Path(home_dir) if home_dir is not None else Path.home()
    slug = _slugify_app_name(app_name)
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME")
    cfg_root = Path(xdg_cfg) if (xdg_cfg and home_dir is None) else (home / ".config")
    return cfg_root / "autostart" / f"{slug}.desktop"


def _split_launch_command(command: str) -> List[str]:
    return [tok for tok in shlex.split(command, posix=True) if tok]


def _read_registered_auto_start_command(
    app_name: str = "QuickAsk",
    *,
    platform_override: Optional[str] = None,
    home_dir: Optional[Path] = None,
) -> str:
    plat = platform_override or ("nt" if os.name == "nt" else sys.platform)
    if plat == "nt":
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, app_name)
                return str(val or "").strip()
        except OSError:
            return ""
    if plat == "darwin":
        plist_path = _macos_launch_agent_path(app_name, home_dir=home_dir)
        if not plist_path.is_file():
            return ""
        try:
            data = plistlib.loads(plist_path.read_bytes())
            args = data.get("ProgramArguments")
            if isinstance(args, list) and args:
                return " ".join(shlex.quote(str(a)) for a in args)
        except Exception:
            return ""
        return ""
    desktop_path = _linux_autostart_path(app_name, home_dir=home_dir)
    if not desktop_path.is_file():
        return ""
    try:
        for line in desktop_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("Exec="):
                return line[5:].strip()
    except OSError:
        return ""
    return ""


def sync_auto_start_command_if_enabled(
    base_dir: Path,
    config_path: Optional[Path] = None,
    app_name: str = "QuickAsk",
    *,
    platform_override: Optional[str] = None,
    home_dir: Optional[Path] = None,
) -> bool:
    """只有当前运行的配置与开机自启使用的配置一致时，才自动更新启动命令。"""
    if not is_auto_start_enabled(app_name, platform_override=platform_override, home_dir=home_dir):
        return False
    desired = get_app_launch_command(base_dir, config_path=config_path)
    try:
        current = _read_registered_auto_start_command(
            app_name,
            platform_override=platform_override,
            home_dir=home_dir,
        )
        if not current or current == desired:
            return False
        default_config = resolve_default_config_path(base_dir).resolve()
        active_config = Path(config_path).resolve() if config_path is not None else default_config
        # QuickAsk 生成的自启命令将带引号的配置路径放在 --silent 前。
        registered = re.search(r'\s--config\s+["\']?([^"\']+)["\']?\s+--silent$', current)
        if not registered and re.search(r'\s--config(?:\s|=)', current):
            return False
        registered_config = Path(registered.group(1)).resolve() if registered else default_config
        if registered_config != active_config:
            return False
        ok, _ = set_auto_start_enabled(
            True,
            command=desired,
            app_name=app_name,
            platform_override=platform_override,
            home_dir=home_dir,
        )
        return ok
    except (OSError, ValueError):
        return False


def is_auto_start_enabled(
    app_name: str = "QuickAsk",
    *,
    platform_override: Optional[str] = None,
    home_dir: Optional[Path] = None,
) -> bool:
    """检查当前用户是否已启用开机自启（Windows 注册表 / macOS LaunchAgents / Linux autostart）。"""
    return bool(
        _read_registered_auto_start_command(
            app_name,
            platform_override=platform_override,
            home_dir=home_dir,
        )
    )


def set_auto_start_enabled(
    enabled: bool,
    command: str = "",
    app_name: str = "QuickAsk",
    *,
    platform_override: Optional[str] = None,
    home_dir: Optional[Path] = None,
) -> Tuple[bool, str]:
    """开启或关闭当前用户开机自动启动（Windows / macOS / Linux，无需管理员权限）。"""
    plat = platform_override or ("nt" if os.name == "nt" else sys.platform)
    if plat == "nt":
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    cmd = (command or "").strip()
                    if not cmd:
                        return False, "Missing launch command"
                    winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(key, app_name)
                    except FileNotFoundError:
                        pass
            return True, ""
        except OSError as exc:
            return False, str(exc)

    if plat == "darwin":
        plist_path = _macos_launch_agent_path(app_name, home_dir=home_dir)
        try:
            if enabled:
                cmd = (command or "").strip()
                if not cmd:
                    return False, "Missing launch command"
                args = _split_launch_command(cmd)
                if not args:
                    return False, "Invalid launch command"
                plist_path.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "Label": f"io.quickask.{_slugify_app_name(app_name)}",
                    "ProgramArguments": args,
                    "RunAtLoad": True,
                }
                plist_path.write_bytes(plistlib.dumps(payload))
            else:
                if plist_path.exists():
                    plist_path.unlink()
            return True, ""
        except (OSError, ValueError) as exc:
            return False, str(exc)

    desktop_path = _linux_autostart_path(app_name, home_dir=home_dir)
    try:
        if enabled:
            cmd = (command or "").strip()
            if not cmd:
                return False, "Missing launch command"
            desktop_path.parent.mkdir(parents=True, exist_ok=True)
            content = (
                "[Desktop Entry]\n"
                "Type=Application\n"
                f"Name={app_name}\n"
                "Comment=QuickAsk Floating Desktop AI Assistant\n"
                f"Exec={cmd}\n"
                "Terminal=false\n"
                "X-GNOME-Autostart-enabled=true\n"
            )
            desktop_path.write_text(content, encoding="utf-8")
        else:
            if desktop_path.exists():
                desktop_path.unlink()
        return True, ""
    except OSError as exc:
        return False, str(exc)


def create_windows_desktop_shortcut(
    target_path: Path,
    *,
    shortcut_name: str = "QuickAsk",
    icon_path: Optional[Path] = None,
    working_dir: Optional[Path] = None,
    description: str = "QuickAsk — Floating Desktop AI Assistant",
) -> Tuple[bool, str]:
    """在当前用户的 Windows 桌面创建标准 .lnk 快捷方式，返回 (ok, path_or_error)。"""
    if os.name != "nt":
        return False, "Desktop shortcut creation is only supported on Windows."
    target = Path(target_path).resolve()
    if not target.exists():
        return False, f"Target executable not found: {target}"
    work = Path(working_dir).resolve() if working_dir else target.parent
    icon = Path(icon_path).resolve() if (icon_path and Path(icon_path).exists()) else target

    def _ps_quote(s: str) -> str:
        return s.replace("'", "''")

    ps_script = (
        "$WshShell = New-Object -ComObject WScript.Shell; "
        "$Desktop = [Environment]::GetFolderPath('Desktop'); "
        f"$Lnk = Join-Path $Desktop '{_ps_quote(shortcut_name)}.lnk'; "
        "$Sc = $WshShell.CreateShortcut($Lnk); "
        f"$Sc.TargetPath = '{_ps_quote(str(target))}'; "
        f"$Sc.WorkingDirectory = '{_ps_quote(str(work))}'; "
        f"$Sc.IconLocation = '{_ps_quote(str(icon))},0'; "
        f"$Sc.Description = '{_ps_quote(description)}'; "
        "$Sc.Save(); "
        "Write-Output $Lnk"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode != 0:
            return False, (res.stderr or res.stdout or "Failed to create shortcut").strip()
        return True, (res.stdout or "").strip()
    except Exception as exc:
        return False, str(exc)
