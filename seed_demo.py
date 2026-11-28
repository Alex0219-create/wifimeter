"""產生過去 45 天的演示數據：同一帳戶在 Home / Office / Cafe 之間切換。
用法：python seed_demo.py           # 加入演示資料
      python seed_demo.py --remove # 移除演示資料
"""
import random
import sys
import time
import datetime

import db

SSIDS = ["Home_5G", "Office-WiFi", "Cafe_Guest"]


def seed():
    db.init_db()
    acc = db.active_account()
    random.seed(20261128)
    now = datetime.datetime.now()
    now_ts = int(time.time())
    rows, events = [], []
    for back in range(45, -1, -1):
        day = now - datetime.timedelta(days=back)
        prev = None
        for ssid in SSIDS:
            if random.random() < 0.25:
                continue
            for _ in range(random.randint(2, 5)):
                hour = random.randint(7, 23)
                minute = random.randint(0, 59)
                ts = int(day.replace(hour=hour, minute=minute, second=0,
                                     microsecond=0).timestamp())
                if ts > now_ts:
                    ts = now_ts - random.randint(60, 7200)
                sec = random.randint(20, 150) * 60
                rate = random.uniform(0.25, 2.4) * 1024 * 1024
                rx = int(sec / 60 * rate * random.uniform(0.7, 1.0))
                tx = int(rx * random.uniform(0.08, 0.3))
                rows.append((ts, db.day_of(ts), ssid, "demo0", rx, tx, sec,
                             "demo", acc))
            if prev and prev != ssid:
                events.append((ts, "ssid_change", ssid, "%s → %s" % (prev, ssid), acc))
            prev = ssid
    with db.connect() as con:
        con.executemany(
            "INSERT INTO samples(ts,day,ssid,iface,rx_delta,tx_delta,online_sec,source,account_id) "
            "VALUES(?,?,?,?,?,?,?,?,?)", rows)
        con.executemany(
            "INSERT INTO events(ts,kind,ssid,note,account_id) VALUES(?,?,?,?,?)", events)
    db.add_event(now_ts, "connect", "Home_5G", "演示資料", acc)
    print("已產生 45 天 / %d 筆用量 / %d 次換 WiFi（帳戶 %s）。啓動：python run.py"
          % (len(rows), len(events), acc))


if __name__ == "__main__":
    if "--remove" in sys.argv:
        db.init_db(); db.delete_demo(); print("已移除演示數據。")
    else:
        seed()
