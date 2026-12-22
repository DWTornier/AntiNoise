"""TornierService · server v1 的本地适配器（离线可用）。

把框架的 `server/route.js` 三个端点搬到 127.0.0.1 的临时端口上，
D1 换成 SQLite，表结构与 `server/schema.sql` 完全一致；CORS 头照旧。
这样无云、无网络的桌面端也能复用同一套事件契约与 /state 回放。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, CF-IPCountry",
    "Access-Control-Max-Age": "86400",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS service_events (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  service TEXT NOT NULL,
  kind    TEXT NOT NULL,
  uid     TEXT DEFAULT '',
  country TEXT DEFAULT '',
  path    TEXT DEFAULT '',
  payload TEXT DEFAULT '{}',
  grp     TEXT DEFAULT '',
  ts      INTEGER DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_svc_events ON service_events(service, ts);
CREATE INDEX IF NOT EXISTS idx_svc_kind ON service_events(service, kind, ts);
CREATE INDEX IF NOT EXISTS idx_svc_group ON service_events(service, grp, id);
"""


class LocalServiceHost:
    def __init__(self, data_dir: Path, service: str = "antinoise"):
        self.db_path = data_dir / "service.sqlite3"
        self.service = service
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0
        with sqlite3.connect(self.db_path) as con:
            con.executescript(SCHEMA)

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/service/event"

    def start(self) -> str:
        host = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass  # 桌面端不产生任何控制台输出

            def _json(self, data, status=200):
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                for k, v in CORS.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self.send_response(204)
                for k, v in CORS.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                if not self.path.endswith("/event"):
                    return self._json({"error": "not found"}, 404)
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    b = json.loads(self.rfile.read(min(length, 65536)) or b"{}")
                except Exception:
                    b = {}
                key = str(b.get("service") or "")[:64]
                if not key:
                    return self._json({"error": "service required"}, 400)
                try:
                    with sqlite3.connect(host.db_path, timeout=5) as con:
                        con.execute(
                            "INSERT INTO service_events (service,kind,uid,country,path,payload,grp,ts) "
                            "VALUES (?,?,?,?,?,?,?,strftime('%s','now'))",
                            (key, str(b.get("kind") or "event")[:40], str(b.get("uid") or "")[:64],
                             self.headers.get("CF-IPCountry") or "XX",
                             str(b.get("path") or "")[:200],
                             json.dumps(b.get("payload") or {}, ensure_ascii=False)[:2000],
                             str(b.get("group") or "")[:64]))
                except Exception:
                    return self._json({"error": "storage unavailable"}, 503)
                self._json({"ok": True})

            def do_GET(self):
                from urllib.parse import parse_qs, urlparse
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if u.path.endswith("/health"):
                    import time
                    return self._json({"ok": True, "platform": "tornier-service-v1", "version": 1,
                                       "service": q.get("key", [""])[0], "ts": int(time.time())})
                if u.path.endswith("/state"):
                    svc = q.get("service", [""])[0][:64]
                    grp = q.get("group", [""])[0][:64]
                    since = int(q.get("since", ["0"])[0] or 0)
                    limit = min(max(int(q.get("limit", ["200"])[0] or 200), 1), 1000)
                    if not svc:
                        return self._json({"error": "service required"}, 400)
                    with sqlite3.connect(host.db_path, timeout=5) as con:
                        rows = con.execute(
                            "SELECT id,kind,uid,path,payload,ts FROM service_events "
                            "WHERE service=? AND grp=? AND id>? ORDER BY id ASC LIMIT ?",
                            (svc, grp, since, limit + 1)).fetchall()
                    has_more = len(rows) > limit
                    events = [{"id": r[0], "kind": r[1], "uid": r[2], "path": r[3],
                               "payload": _parse(r[4]), "ts": r[5]} for r in rows[:limit]]
                    return self._json({"events": events,
                                       "next": events[-1]["id"] if events else since,
                                       "hasMore": has_more})
                return self._json({"error": "not found"}, 404)

        class QuietServer(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass  # 客户端提前断开时绝不向 stderr/控制台输出

        self._httpd = QuietServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True,
                                        name="tornier-local-host")
        self._thread.start()
        return self.endpoint

    def stats(self, service: str | None = None):
        svc = service or self.service
        try:
            with sqlite3.connect(self.db_path, timeout=5) as con:
                total = con.execute("SELECT COUNT(*) FROM service_events WHERE service=?", (svc,)).fetchone()[0]
                kinds = con.execute("SELECT kind, COUNT(*) FROM service_events WHERE service=? "
                                    "GROUP BY kind ORDER BY 2 DESC LIMIT 6", (svc,)).fetchall()
                recent = con.execute("SELECT id,kind,ts,payload FROM service_events WHERE service=? "
                                     "ORDER BY id DESC LIMIT 12", (svc,)).fetchall()
            return {"total": total, "kinds": kinds, "recent": recent}
        except Exception:
            return {"total": 0, "kinds": [], "recent": []}

    def stop(self):
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()


def _parse(s):
    try:
        return json.loads(s)
    except Exception:
        return {}
