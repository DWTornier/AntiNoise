"""TornierService · client v1 的 Python 移植（契约见框架 contract.md）。

自动：pageview、30s heartbeat、匿名设备 ID；业务指标用 event()/metric()。
后台队列上报，失败静默忽略 —— 与浏览器 SDK 的「降级安全」一致。
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import urllib.request
from pathlib import Path


def _new_uid() -> str:
    return "v-" + format(int(time.time() * 1000), "x") + "-" + os.urandom(6).hex()


class TornierService:
    version = 1

    def __init__(self, service: str, endpoint: str, data_dir: Path):
        self.service = service
        self.endpoint = endpoint.rstrip("/")
        self.data_dir = data_dir
        self.uid_path = data_dir / "tornier-vid"
        self.uid = self._uid()
        self.group = ""
        self._q: queue.Queue = queue.Queue(maxsize=512)
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._run, daemon=True, name="tornier-report")
        self._hb = threading.Thread(target=self._heartbeat, daemon=True, name="tornier-heartbeat")

    def _uid(self) -> str:
        try:
            if self.uid_path.exists():
                v = self.uid_path.read_text(encoding="utf-8").strip()
                if v:
                    return v
            v = _new_uid()
            self.uid_path.write_text(v, encoding="utf-8")
            return v
        except Exception:
            return _new_uid()

    def set_group(self, group: str):
        self.group = (group or "")[:64]

    def _post(self, body: dict):
        try:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(self.endpoint, data=data, method="POST",
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=2.0) as r:
                r.read()
        except Exception:
            pass

    def _run(self):
        while not self._stop.is_set():
            try:
                body = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            if body is None:
                break
            self._post(body)

    def _heartbeat(self):
        while not self._stop.wait(30.0):
            self.event("heartbeat")

    def start(self):
        if not self._worker.is_alive():
            self._worker.start()
            self._hb.start()
        self.event("pageview")
        self.event("heartbeat")

    def stop(self):
        self._stop.set()
        try:
            self._q.put_nowait(None)
        except Exception:
            pass

    def event(self, kind: str, payload: dict | None = None, group: str | None = None):
        body = {
            "service": self.service,
            "kind": str(kind or "event")[:40],
            "uid": self.uid,
            "path": "/desktop",
            "payload": payload or {},
        }
        g = self.group if group is None else group
        if g:
            body["group"] = str(g)[:64]
        try:
            self._q.put_nowait(body)
        except Exception:
            pass

    def metric(self, name: str, value):
        self.event("metric", {"name": name, "value": value})

    def param(self, name: str, value):
        self.event("param", {"name": str(name)[:60], "value": str(value)[:60]})

    def set_user(self, user: str, extra: dict | None = None):
        self.event("session", {"user": str(user)[:64], "extra": extra or {}})

    # 伪云同步：按 since 游标回放事件流
    def state(self, since: int = 0, group: str = "", limit: int = 200):
        url = (f"{self.endpoint.rsplit('/api/', 1)[0]}/api/service/state"
               f"?service={self.service}&group={group}&since={since}&limit={limit}")
        try:
            with urllib.request.urlopen(url, timeout=2.0) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            return {"events": [], "next": since, "hasMore": False}

    def health(self):
        url = f"{self.endpoint.rsplit('/api/', 1)[0]}/api/service/health?key={self.service}"
        try:
            with urllib.request.urlopen(url, timeout=2.0) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            return {}
