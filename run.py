"""WiFi 用量記錄器 v3 — 電腦端主入口（選配，手機可獨立運行）

    python run.py                  採集 30 秒一次 + 網頁（推薦）
    python run.py --power-save     採集 60 秒、網頁 120 秒，最省電
    python run.py --demo           首次啟動並產生演示數據
    python run.py --port 9000      改埠號
    python run.py --no-collector   只開網頁（純查看端，零採集喚醒）
"""
import argparse
import sys
import threading
import time

import db
import core
import server

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def collector_loop(interval, verbose=False):
    while True:
        try:
            r = core.collect_once(interval)
            if verbose:
                print(f'[{time.strftime("%H:%M:%S")}] [{r["account_id"]}] {r["ssid"]} '
                      f'↓{r["rx_delta"]/1024:.0f}KB ↑{r["tx_delta"]/1024:.0f}KB '
                      f'{r["online_sec"]:.0f}s')
        except Exception as e:
            print("採集失敗：", e)
        time.sleep(interval)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=int, default=30, help="採集秒數，預設 30")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--demo", action="store_true", help="載入 45 天演示數據")
    ap.add_argument("--no-collector", action="store_true")
    ap.add_argument("--power-save", action="store_true",
                    help="採集 60 秒、網頁輪詢 120 秒")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    db.init_db()
    if args.demo:
        import seed_demo
        seed_demo.seed()

    interval = 60 if args.power_save else args.interval
    poll = 120 if args.power_save else 60
    power = {"poll_sec": poll, "mode": "極省電" if args.power_save else "省電",
             "collect_sec": interval}

    if not args.no_collector:
        threading.Thread(target=collector_loop,
                         args=(interval, args.verbose), daemon=True).start()

    ip = server.lan_ip()
    print("=" * 56)
    print("  WiFi 用量記錄器 v3 · %s（選配端）" % power["mode"])
    print("  帳戶：   %s（換 WiFi 不拆帳）" % db.active_account())
    print("  本機：   http://127.0.0.1:%d" % args.port)
    print("  手機/平板（同一 WiFi）：http://%s:%d" % (ip, args.port))
    print("  採集每 %d 秒 · 網頁前景每 %d 秒 · 背景不發請求" % (interval, poll))
    print("  資料：   %s" % db.DB_PATH)
    print("  結束：   Ctrl + C")
    print("=" * 56)
    sys.stdout.flush()
    server.serve(args.host, args.port, power)


if __name__ == "__main__":
    main()
