# -*- mode: python ; coding: utf-8 -*-
# Native one-directory distribution; Qt hooks collect Qt libraries, plugins and QML imports.
from pathlib import Path
import sys
from PyInstaller.utils.hooks import copy_metadata, collect_submodules

root = Path(SPECPATH).parent
src = root / "src"
assets = src / "parquet_studio" / "assets"
analysis = Analysis(
    [str(root / "scripts" / "frozen_entry.py")],
    pathex=[str(src)],
    binaries=[],
    datas=[(str(src / "parquet_studio" / "qml"), "parquet_studio/qml"),
           (str(assets / "parquet-studio.png"), "parquet_studio/assets")] + copy_metadata("parquet-studio"),
    hiddenimports=["_duckdb", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickControls2",
                   "PySide6.QtMultimedia", "PySide6.QtNetwork"] + collect_submodules("duckdb"),
    excludes=["tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6.QtWebEngineCore",
              "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick"],
    noarchive=False,
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="ParquetStudio",
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False,
          icon=str(assets / "parquet-studio.ico") if sys.platform == "win32" else None)
coll = COLLECT(exe, analysis.binaries, analysis.datas, strip=False, upx=False, name="ParquetStudio")
