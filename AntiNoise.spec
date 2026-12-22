# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 规格：小型窗口化启动器 exe + _internal 运行库（onedir）。

关键点：console=False（绝不产生命令行黑窗）、图标、Material Symbols 字体、
sounddevice 的 PortAudio DLL、剔除 conda 环境里庞大的无关包。
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH)
SITE = None
import sounddevice as _sd  # noqa: E402  (仅用于定位随 wheel 附带的 PortAudio DLL)
SITE = Path(_sd.__file__).parent.parent / "_sounddevice_data" / "portaudio-binaries"

portaudio = []
for name in ("libportaudio64bit.dll", "libportaudio64bit-asio.dll"):
    f = SITE / name
    if f.exists():
        portaudio.append((str(f), "_sounddevice_data/portaudio-binaries"))

datas = [
    (str(ROOT / "assets" / "MaterialSymbolsOutlined.ttf"), "assets"),
    (str(ROOT / "assets" / "antinoise.ico"), "assets"),
] + portaudio

excludes = [
    "scipy", "matplotlib", "pandas", "tkinter", "PIL", "torch", "tensorflow",
    "numba", "librosa", "sklearn", "cv2", "IPython", "jupyter", "notebook",
    "gradio", "fastapi", "flask", "sqlalchemy", "pydantic", "cryptography",
    "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore", "PySide6.QtQuick",
    "PySide6.QtQml", "PySide6.Qt3DCore", "PySide6.QtCharts", "PySide6.QtMultimedia",
    "PySide6.QtNetwork", "PySide6.QtTest", "PySide6.QtSql", "PySide6.QtOpenGL",
    "PySide6.QtPdf", "PySide6.QtSvg", "PySide6.QtDesigner", "PySide6.QtHelp",
]

a = Analysis(
    [str(ROOT / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=["sounddevice", "_sounddevice", "_cffi_backend", "_sounddevice_data"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
# PySide6 的钩子会把整套 Qt 都收进来；这里只保留 QtCore/Gui/Widgets 与 qwindows 平台插件
DROP = (
    "Qt6Quick", "Qt6Qml", "Qt6Pdf", "Qt6OpenGL", "Qt6Network", "Qt6Svg",
    "Qt6Test", "Qt6Sql", "Qt6Multimedia", "Qt6WebSockets", "Qt6SerialPort",
    "Qt6Charts", "Qt6Designer", "Qt6Help", "Qt63D", "Qt6DataVisualization",
    "opengl32sw", "qdirect2d", "qminimal", "qoffscreen", "qwebgl",
)
a.binaries = [b for b in a.binaries if not any(k in b[0] for k in DROP)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AntiNoise",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,                       # ← 无命令行黑窗
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "antinoise.ico"),
    version=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="AntiNoise",
)
