"""日／月／帳戶總覽聚合與 CSV 匯出。"""
import csv
import io
import time
import datetime

import db

MB = 1024 * 1024


def range_start(kind):
    now = datetime.datetime.now()
    if kind == "all":
        return 0
    if kind == "today":
        d = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif kind == "month":
        d = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    elif kind == "7d":
        d = (now - datetime.timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
    elif kind == "30d":
        d = (now - datetime.timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0)
    elif kind == "year":
        d = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        d = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def _rows(kind, acc):
    start = range_start(kind)
    with db.connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT day, ssid, SUM(rx_delta) rx, SUM(tx_delta) tx, SUM(online_sec) sec "
            "FROM samples WHERE ts>=? AND account_id=? "
            "GROUP BY day, ssid ORDER BY day", (start, acc))]


def _account_block(acc):
    """跨所有時間、所有 SSID、所有裝置的帳戶總覽。"""
    with db.connect() as con:
        r = con.execute(
            "SELECT COALESCE(SUM(rx_delta),0) rx, COALESCE(SUM(tx_delta),0) tx, "
            "COALESCE(SUM(online_sec),0) sec, COUNT(DISTINCT day) days, "
            "COUNT(DISTINCT ssid) ssids, MIN(ts) first_ts "
            "FROM samples WHERE account_id=?", (acc,)).fetchone()
        switches = con.execute(
            "SELECT COUNT(*) c FROM events WHERE account_id=? AND kind='ssid_change'",
            (acc,)).fetchone()["c"]
        devs = con.execute(
            "SELECT COUNT(DISTINCT device_id) c FROM device_sessions_v2 WHERE account_id=?",
            (acc,)).fetchone()["c"]
        a = con.execute(
            "SELECT account_id, display_name, created_ts FROM accounts WHERE account_id=?",
            (acc,)).fetchone()
    return {
        "account_id": acc,
        "name": a["display_name"] if a else acc,
        "created_ts": a["created_ts"] if a else 0,
        "rx": r["rx"], "tx": r["tx"], "sec": r["sec"],
        "total": r["rx"] + r["tx"],
        "days": r["days"], "ssids": r["ssids"],
        "switches": switches, "devices": devs,
        "first_ts": r["first_ts"] or 0,
    }


def summary(kind="today", accrue=True):
    if accrue:
        db.accrue_online()          # 讀報表順手結算時長，手機完全不必送心跳
    acc = db.active_account()
    rows = _rows(kind, acc)
    by_ssid, daily = {}, {}
    for r in rows:
        s = by_ssid.setdefault(r["ssid"], {"ssid": r["ssid"], "rx": 0, "tx": 0, "sec": 0.0})
        s["rx"] += r["rx"]; s["tx"] += r["tx"]; s["sec"] += r["sec"]
        d = daily.setdefault(r["day"], {"day": r["day"], "rx": 0, "tx": 0, "sec": 0.0})
        d["rx"] += r["rx"]; d["tx"] += r["tx"]; d["sec"] += r["sec"]

    total_rx = sum(x["rx"] for x in rows)
    total_tx = sum(x["tx"] for x in rows)
    total_sec = sum(x["sec"] for x in rows)

    start = range_start(kind)
    if kind == "all":
        cur = (datetime.datetime.strptime(min(r["day"] for r in rows), "%Y-%m-%d")
               if rows else datetime.datetime.now())
    else:
        cur = datetime.datetime.fromtimestamp(start)
    end = datetime.datetime.now()
    series = []
    while cur.date() <= end.date():
        key = cur.strftime("%Y-%m-%d")
        series.append(daily.get(key, {"day": key, "rx": 0, "tx": 0, "sec": 0.0}))
        cur += datetime.timedelta(days=1)

    day_key = time.strftime("%Y-%m-%d", time.localtime(start)) if start else "1970-01-01"
    with db.connect() as con:
        dev = [dict(r) for r in con.execute(
            "SELECT device_id, device_name, SUM(online_sec) sec, "
            "SUM(rx_delta) rx, SUM(tx_delta) tx FROM device_sessions_v2 "
            "WHERE account_id=? AND day>=? "
            "GROUP BY device_id, device_name ORDER BY sec DESC", (acc, day_key))]
        state = [dict(r) for r in con.execute(
            "SELECT device_id, device_name, ssid, online, since_ts "
            "FROM device_state WHERE account_id=? ORDER BY online DESC, device_name", (acc,))]

    return {
        "range": kind,
        "generated_at": int(time.time()),
        "totals": {"rx": total_rx, "tx": total_tx, "sec": total_sec,
                   "total": total_rx + total_tx},
        "account": _account_block(acc),
        "accounts": db.list_accounts(),
        "by_ssid": sorted(by_ssid.values(), key=lambda x: -(x["rx"] + x["tx"])),
        "daily": series,
        "devices": dev,
        "device_state": state,
        "status": db.get_meta("status") or {},
        "events": recent_events(8, acc),
    }


def recent_events(limit, acc):
    with db.connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT ts, kind, ssid, note FROM events WHERE account_id=? "
            "ORDER BY id DESC LIMIT ?", (acc, limit))]


def export_csv(kind="month"):
    acc = db.active_account()
    rows = _rows(kind, acc)
    a = _account_block(acc)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["帳戶", a["name"], "區間", kind])
    w.writerow(["帳戶累計(MB)", f'{a["total"]/MB:.2f}',
                "用過的 WiFi", a["ssids"], "切換次數", a["switches"]])
    w.writerow([])
    w.writerow(["日期", "WiFi / 來源", "下載(MB)", "上傳(MB)", "合計(MB)", "連線(分鐘)"])
    tr = tt = ts = 0
    for r in rows:
        w.writerow([r["day"], r["ssid"],
                    f'{r["rx"] / MB:.2f}', f'{r["tx"] / MB:.2f}',
                    f'{(r["rx"] + r["tx"]) / MB:.2f}', f'{r["sec"] / 60:.1f}'])
        tr += r["rx"]; tt += r["tx"]; ts += r["sec"]
    w.writerow(["合計", "", f"{tr / MB:.2f}", f"{tt / MB:.2f}",
                f"{(tr + tt) / MB:.2f}", f"{ts / 60:.1f}"])
    return "\ufeff" + buf.getvalue()   # BOM：Excel 直接開啟不亂碼
