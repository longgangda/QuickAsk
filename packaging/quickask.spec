# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for QuickAsk Windows portable package."""

import importlib.util
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "config.example.json"), "."),
    (str(ROOT / "LICENSE"), "."),
]

hiddenimports = [
    "PyQt5.QtWebChannel",
    "PyQt5.QtWebEngineWidgets",
    "PyQt5.QtNetwork",
    "sqlite3",
    "winreg",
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
]

# 条件收集 keyring 及其 Windows 凭据后端与 dist-info metadata（Release 环境含 keyring；本地未装时优雅跳过）
if importlib.util.find_spec("keyring") is not None:
    hiddenimports += collect_submodules(
        "keyring",
        filter=lambda name: ".tests" not in name and not name.endswith(".testing"),
    )
    try:
        datas += copy_metadata("keyring")
    except Exception:
        pass

if importlib.util.find_spec("win32ctypes") is not None:
    hiddenimports += collect_submodules(
        "win32ctypes",
        filter=lambda name: ".tests" not in name,
    )
    hiddenimports.append("win32ctypes.pywin32")

hiddenimports = list(dict.fromkeys(hiddenimports))

icon_file = ROOT / "assets" / "quickask.ico"

a = Analysis(
    [str(ROOT / "quickask.pyw")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest"],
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
