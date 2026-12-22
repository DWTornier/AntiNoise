"""AntiNoise 启动入口。PyInstaller --windowed 打包后没有任何控制台窗口。"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "assets"
    return Path(__file__).resolve().parent.parent / "assets"


def main():
    # windowed 模式下 stdout/stderr 可能为 None，统一重定向到日志，避免任何黑窗/异常弹窗
    import io
    try:
        log = Path(os.environ.get("APPDATA") or os.path.expanduser("~")) / "AntiNoise" / "launch.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = io.TextIOWrapper(open(log, "ab", buffering=0), encoding="utf-8",
                                                  errors="replace", write_through=True)
    except Exception:
        sys.stdout = sys.stderr = io.StringIO()

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    try:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setApplicationName("AntiNoise")
    app.setQuitOnLastWindowClosed(True)

    from .theme import load_icon_font
    assets = resource_dir()
    load_icon_font(assets)
    ico = assets / "antinoise.ico"
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))

    from .window import MainWindow
    win = MainWindow(assets)
    win.setWindowIcon(QIcon(str(ico)) if ico.exists() else QIcon())
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
