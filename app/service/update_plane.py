"""TornierUpdate v1 · 本地实现（框架 update/contract.md）。

静态清单：GET {base}/manifest.json → 语义化版本比较 → 下载产物 →
校验 size / sha256 → 原子替换（target.old 保留一层）→ 写 current.json → 回滚。
与 update/agent/update-agent.mjs 的契约一致，只是把入参换成 Python 对象。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urljoin


def cmp(a: str, b: str) -> int:
    pa = [int(x) if x.isdigit() else 0 for x in str(a or "0.0.0").split(".")]
    pb = [int(x) if x.isdigit() else 0 for x in str(b or "0.0.0").split(".")]
    for i in range(max(len(pa), len(pb))):
        if (pa[i] if i < len(pa) else 0) != (pb[i] if i < len(pb) else 0):
            return 1 if (pa[i] if i < len(pa) else 0) > (pb[i] if i < len(pb) else 0) else -1
    return 0


def current_path(install_dir: Path) -> Path:
    return install_dir / "current.json"


def read_current(install_dir: Path, app: str = "antinoise") -> dict:
    try:
        return json.loads(current_path(install_dir).read_text(encoding="utf-8"))
    except Exception:
        return {"app": app, "version": "0.0.0", "prev": None, "installedAt": None}


def write_current(install_dir: Path, data: dict):
    current_path(install_dir).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_json(url: str, timeout: float = 6.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def fetch_manifest(base: str, app: str, channel: str, version: str):
    """两种等价形态：静态清单 / 托管 /check 端点。"""
    base = base.strip().rstrip("/")
    if not base:
        raise ValueError("未配置更新源")
    if base.endswith("/check"):
        url = f"{base}?app={app}&channel={channel}&version={version}"
        status, data = get_json(url)
        return None if status == 204 else data
    url = base if base.endswith(".json") else urljoin(base + "/", "manifest.json")
    _, data = get_json(url)
    if cmp(data.get("version", "0.0.0"), version) <= 0:
        return None
    return data


def download(manifest: dict, base: str) -> bytes:
    art = manifest.get("artifact") or {}
    base = base.strip().rstrip("/")
    if base.endswith(".json"):
        manifest_url = base
    elif base.endswith("/check"):
        manifest_url = base[:-len("/check")] + "/manifest.json"
    else:
        manifest_url = base + "/manifest.json"
    url = urljoin(manifest_url, str(art.get("url") or ""))
    with urllib.request.urlopen(url, timeout=30) as r:
        data = r.read()
    if int(art.get("size") or len(data)) != len(data):
        raise ValueError("产物大小不符")
    if hashlib.sha256(data).hexdigest().lower() != str(art.get("sha256") or "").lower():
        raise ValueError("SHA-256 校验失败")
    return data


def apply(install_dir: Path, manifest: dict, data: bytes) -> str:
    target_name = str((manifest.get("apply") or {}).get("target") or "")
    if not target_name:
        raise ValueError("清单缺少 apply.target")
    target = Path(target_name) if os.path.isabs(target_name) else install_dir / target_name
    if target.resolve() == Path(sys.executable).resolve():
        raise ValueError("不能替换正在运行的启动器 exe，请用目录型产物")
    new = target.with_name(target.name + ".new")
    old = target.with_name(target.name + ".old")
    new.write_bytes(data)
    try:
        if old.exists():
            old.unlink()
        had = target.exists()
        if had:
            os.replace(target, old)
        os.replace(new, target)
    except Exception:
        if new.exists():
            new.unlink()
        raise
    cur = read_current(install_dir, manifest.get("app", "antinoise"))
    write_current(install_dir, {
        "app": manifest.get("app", cur.get("app")), "version": manifest.get("version"),
        "prev": cur.get("version"), "installedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    return str(target)


def rollback(install_dir: Path) -> str:
    cur = read_current(install_dir)
    target = install_dir / "payload.bin"
    old = target.with_name(target.name + ".old")
    if not old.exists():
        # 从 current.json 的 apply.target 无法反推时，找唯一的 .old
        cands = list(install_dir.glob("*.old"))
        if not cands:
            raise ValueError("没有可回滚的 .old 产物")
        old = cands[0]
        target = old.with_name(old.name[:-4])
    if target.exists():
        target.unlink()
    os.replace(old, target)
    write_current(install_dir, {
        "app": cur.get("app"), "version": cur.get("prev") or "0.0.0",
        "prev": cur.get("version"), "installedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    return str(target)
