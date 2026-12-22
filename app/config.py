"""配置持久化：%APPDATA%/AntiNoise/config.json（无黑窗、无 stdout 输出）。"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS = {
    "scheme": "极夜蓝",
    "dark": True,
    "dynamic": False,
    "seed": None,
    "group": "",
    "update_base": "",
    "params": {},
    "shat": None,
    "fhat": None,
    "fb_confidence": 0.0,
}

_path: Path | None = None


def data_dir() -> Path:
    global _path
    if _path is None:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        _path = Path(base) / "AntiNoise"
        _path.mkdir(parents=True, exist_ok=True)
    return _path


def load() -> dict:
    cfg = dict(DEFAULTS)
    f = data_dir() / "config.json"
    try:
        if f.exists():
            cfg.update(json.loads(f.read_text(encoding="utf-8")))
    except Exception:
        pass
    cfg["params"] = dict(cfg.get("params") or {})
    return cfg


def save(cfg: dict):
    try:
        (data_dir() / "config.json").write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
