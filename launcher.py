"""AntiNoise.exe 入口（PyInstaller --windowed / --onedir）。"""
import sys

from app.main import main

sys.exit(main())
