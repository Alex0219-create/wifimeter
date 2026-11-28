"""本機 HTTP 服務（v2 省電版）

省電關鍵：客戶端不必輪詢。手機只在「連上 / 換 WiFi / 離開」送 1 次，
在線時長由伺服端在每次讀報表時用時間差懶結算。

  GET  /api/summary?range=today|7d|month|30d|year|all
  GET  /api/export.csv?range=...
  GET  /api/status
  GET  /api/account                 帳戶列表 + 目前帳戶
  POST /api/account                {"account_id":"...","name":"...","activate":true}
  POST /api/session                {"event":"connect|ssid_change|disconnect", ...}
  POST /api/ingest                單筆流量（向後相容）
  POST /api/ingest_batch          {"samples":[...]}  Android 一天上傳一次
"""
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import db
import report

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
STATIC = {"app.js": "application/javascript; charset=utf-8",
          "style.css": "text/css; charset=utf-8"}
RANGES = {"today", "7d", "month", "30d", "year", "all"}
IDLE_AFTER = 900     # 15 分鐘沒訊號自動視為離線，避免直接砍掉 App 還一直計時


def lan_ip():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


class Handler(BaseHTTPRequestHandler):
    server_version = "WiFiMeter/3.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def do_GET(self):
        u = urlparse(self.path)
        p, q = u.path, parse_qs(u.query)
        rng = (q.get("range") or ["today"])[0]
        if rng not in RANGES:
            rng = "today"

        if p in ("/", "/index.html"):
            try:
                with open(os.path.join(WEB, "index.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                self._send(500, "找不到 web/index.html")
            return
        if p.lstrip("/") in STATIC:
            name = p.lstrip("/")
            try:
                with open(os.path.join(WEB, name), "rb") as f:
                    self._send(200, f.read(), STATIC[name])
            except OSError:
                self._send(404, "not found")
            return
        if p == "/api/summary":
            self._json(report.summary(rng)); return
        if p == "/api/status":
            st = db.get_meta("status") or {}
            self._json({"status": st, "lan_ip": lan_ip(),
                        "account_id": db.active_account(),
                        "age_sec": int(time.time()) - st.get("ts", 0) if st else None})
            return
        if p == "/api/account":
            self._json({"active": db.active_account(), "accounts": db.list_accounts()})
            return
        if p == "/api/export.csv":
            self._send(200, report.export_csv(rng), "text/csv; charset=utf-8",
                       {"Content-Disposition": f'attachment; filename="wifi_{rng}.csv"'})
            return
        if p == "/api/power":
            cfg = db.get_meta("power") or {}
            self._json({"poll_sec": cfg.get("poll_sec", 60),
                        "idle_after": IDLE_AFTER,
                        "mode": cfg.get("mode", "省電")})
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path).path
        b = self._body()
        now = int(time.time())
        day = db.day_of(now)
        acc = str(b.get("account_id") or db.active_account())[:64]

        if p == "/api/session":
            did = str(b.get("id") or b.get("device") or "browser")[:64]
            name = str(b.get("name") or "未命名裝置")[:64]
            ev = str(b.get("event") or "connect")
            if ev not in ("connect", "ssid_change", "disconnect"):
                ev = "connect"
            db.session_event(now, did, name, ev,
                             ssid=str(b.get("ssid") or "")[:128] or None,
                             from_ssid=str(b.get("from_ssid") or "")[:128] or None,
                             account_id=acc, idle_after=IDLE_AFTER)
            self._json({"ok": True, "event": ev, "account_id": acc,
                        "note": "時長由伺服端結算，不用再送心跳"})
            return

        # 向後相容舊版心跳：直接轉成一次 connect 事件
        if p == "/api/heartbeat":
            db.session_event(now, str(b.get("id") or "browser")[:64],
                             str(b.get("name") or "舊版裝置")[:64], "connect",
                             account_id=acc, idle_after=IDLE_AFTER)
            self._json({"ok": True, "legacy": True}); return

        if p == "/api/account":
            aid = str(b.get("account_id") or "")[:64]
            if not aid:
                self._json({"error": "account_id 必填"}, 400); return
            db.ensure_account(aid, str(b.get("name") or "")[:64] or None)
            if b.get("activate"):
                db.set_active_account(aid)
            self._json({"ok": True, "active": db.active_account(),
                        "accounts": db.list_accounts()})
            return

        if p in ("/api/ingest", "/api/ingest_batch"):
            if p == "/api/ingest_batch":
                items = b.get("samples") or []
                ev_items = b.get("events") or []
            else:
                items, ev_items = [b], []

            rows = []
            for it in items[:500]:
                ts = int(it.get("ts") or now)
                rows.append({
                    "ts": ts, "day": db.day_of(ts),
                    "ssid": str(it.get("ssid") or "(裝置上報)")[:128],
                    "rx_delta": max(0, int(it.get("rx_delta") or 0)),
                    "tx_delta": max(0, int(it.get("tx_delta") or 0)),
                    "online_sec": max(0, float(it.get("online_sec") or 0)),
                    "external_id": str(it.get("external_id") or "")[:96] or None,
                    "account_id": str(it.get("account_id") or acc)[:64],
                    "source": "device:" + str(it.get("device") or it.get("client") or "sync")[:48],
                })

            n, accepted_ids, accepted = db.insert_samples(rows, acc) if rows else (0, [], [])

            # 只對「真正新收下」的列累加裝置時長，重複上傳不會加倍
            did = str(b.get("device") or "phone")[:64]
            for r in accepted:
                db.upsert_device(now, r["day"], did,
                                 str(b.get("name") or did)[:64],
                                 online_sec=r["sec"], rx_delta=r["rx"],
                                 tx_delta=r["tx"], account_id=r["acc"])

            ev_rows = [{
                "ts": int(e.get("ts") or now),
                "kind": str(e.get("kind") or "connect")[:32],
                "ssid": str(e.get("ssid") or "")[:128],
                "note": str(e.get("note") or "")[:128],
                "external_id": str(e.get("external_id") or "")[:96] or None,
                "account_id": str(e.get("account_id") or acc)[:64],
            } for e in ev_items[:200]]
            n_ev, ev_ids = db.insert_events(ev_rows, acc) if ev_rows else (0, [])

            self._json({"ok": True, "written": n, "events_written": n_ev,
                        "accepted_ids": accepted_ids, "accepted_event_ids": ev_ids,
                        "account_id": acc})
            return

        self._json({"error": "not found"}, 404)


def serve(host="0.0.0.0", port=8765, power=None):
    db.set_meta("power", power or {"poll_sec": 60, "mode": "省電"})
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
