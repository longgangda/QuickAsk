# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller cross-platform spec for QuickAsk (Windows / macOS / Linux, PyQt6)."""

import importlib.util
import runpy
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = Path(SPECPATH).resolve().parent
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "config.example.json"), "."),
    (str(ROOT / "LICENSE"), "."),
]

hiddenimports = [
    "PyQt6.QtWebChannel",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtNetwork",
    "PyQt6.sip",
    "sqlite3",
    "i18n",
    "platform_utils",
    "providers",
    "agent_tools",
    "history_store",
    "capture",
    "tray_menu",
    "ui_popup",
    "refboard_store",
    "pin_window",
    "refboard_window",
    "ui_corners",
    "updater",
    "video_pin",
]

if IS_WIN:
    hiddenimports.append("winreg")
    if importlib.util.find_spec("win32ctypes") is not None:
        hiddenimports += collect_submodules(
            "win32ctypes",
            filter=lambda name: ".tests" not in name,
        )
        hiddenimports.append("win32ctypes.pywin32")
else:
    if importlib.util.find_spec("pynput") is not None:
        hiddenimports += collect_submodules(
            "pynput",
            filter=lambda name: ".tests" not in name,
        )

# 条件收集 keyring 及其各平台凭据后端与 dist-info metadata（未装时优雅跳过）
if importlib.util.find_spec("keyring") is not None:
    hiddenimports += collect_submodules(
        "keyring",
        filter=lambda name: ".tests" not in name and not name.endswith(".testing"),
    )
    try:
        datas += copy_metadata("keyring")
    except Exception:
        pass

hiddenimports = list(dict.fromkeys(hiddenimports))

if IS_WIN:
    icon_file = ROOT / "assets" / "quickask.ico"
elif IS_MAC:
    icon_file = ROOT / "assets" / "quickask.icns"
else:
    icon_file = ROOT / "assets" / "quickask.png"

a = Analysis(
    [str(ROOT / "quickask.pyw")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest", "PyQt5"],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="QuickAsk",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(icon_file) if icon_file.exists() else None,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="QuickAsk",
)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="QuickAsk.app",
        icon=str(icon_file) if icon_file.exists() else None,
        bundle_identifier="io.quickask.app",
        info_plist={
            "CFBundleName": "QuickAsk",
            "CFBundleDisplayName": "QuickAsk",
            "CFBundleShortVersionString": runpy.run_path(str(ROOT / "updater.py"))["APP_VERSION"],
            "NSHighResolutionCapable": True,
            "LSUIElement": True,
            "NSScreenCaptureUsageDescription": "QuickAsk needs Screen Recording permission to capture screen regions and pin screenshots.",
            "NSAppleEventsUsageDescription": "QuickAsk uses Apple Events to detect the active application and copy highlighted text on hotkey.",
        },
    )
