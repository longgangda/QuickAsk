# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for QuickAsk Windows portable package."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "config.example.json"), "."),
    (str(ROOT / "LICENSE"), "."),
]

icon_file = ROOT / "assets" / "quickask.ico"

a = Analysis(
    [str(ROOT / "quickask.pyw")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[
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
    ],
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
