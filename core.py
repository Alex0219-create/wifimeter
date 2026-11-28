"""採集核心（v2 省電版）

- 預設 30 秒才醒一次（可調 60）；用累計值差量，降頻不會漏流量
- 流量與時長一律掛到 active_account，換 SSID 只是維度變了，不會另開一份
- 切換 A→B 的中間不中斷連續時長，並記 ssid_change 事件
"""
import platform
import re
import subprocess
import time

import psutil

import db

UNKNOWN_SSID = "(未連 WiFi / 有線)"


def _run(cmd, timeout=4):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           errors="ignore", timeout=timeout)
        return (r.stdout or "") + (r.stderr or "")
    except Exception:
        return ""


def detect_ssid():
    sys = platform.system()
    if sys == "Windows":
        out = _run(["netsh", "wlan", "show", "interfaces"])
        for line in out.splitlines():
            if ":" not in line or "SSID" not in line.upper():
                continue
            left = line.split(":", 1)[0].strip().upper()
            if left.startswith("BSSID"):
                continue
            val = line.split(":", 1)[1].strip()
            if val and val.lower() not in ("n/a", "none"):
                return val
    elif sys == "Darwin":
        out = _run(["networksetup", "-getairportnetwork", "en0"])
        m = re.search(r"(?:Current Wi-Fi Network|目前 Wi-Fi 網路)\s*:\s*(.+)", out)
        if not m:
            m = re.search(r":\s*([^\n]+)", out)
        if m and "not a Wi-Fi" not in m.group(1) and "不是" not in m.group(1):
            return m.group(1).strip()
    else:
        out = _run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"])
        for line in out.splitlines():
            if line.startswith("yes:"):
                val = line.split(":", 1)[1].strip()
                if val:
                    return val
        val = _run(["iwgetid", "-r"]).strip()
        if val:
            return val
    return None


_VIRTUAL = ("lo", "loopback", "sit", "tun", "tap", "veth", "docker", "virbr",
            "vmnet", "vbox", "utun", "awdl", "llw", "bridge", "br-", "ham", "blue")


def wifi_counters():
    stats = psutil.net_io_counters(pernic=True)
    phys = [(n, c) for n, c in stats.items()
            if not any(n.lower().startswith(v) for v in _VIRTUAL)]
    if not phys:
        return None, 0, 0
    for name, c in phys:
        if re.search(r"(wlan|wlp|wlo|wi-?fi|wireless|airport|802\.11)", name, re.I):
            return name, c.bytes_recv, c.bytes_sent
    return phys[0][0], phys[0][1].bytes_recv, phys[0][2].bytes_sent


def read_current():
    ssid = detect_ssid()
    iface, rx, tx = wifi_counters()
    return {"ssid": ssid or UNKNOWN_SSID, "connected": bool(ssid),
            "iface": iface, "rx": rx, "tx": tx, "ts": int(time.time())}


def collect_once(interval=30):
    cur = read_current()
    now = cur["ts"]
    acc = db.active_account()
    last = db.get_meta("last")
    rx_delta = tx_delta = 0
    online = 0.0
    note = ""

    if last:
        same_iface = last.get("iface") == cur["iface"]
        if same_iface and cur["rx"] >= last.get("rx", 0) and cur["tx"] >= last.get("tx", 0):
            rx_delta = cur["rx"] - last["rx"]
            tx_delta = cur["tx"] - last["tx"]
        else:
            note = "介面切換或計數器歸零，本次不計流量"
            db.add_event(now, "reset", cur["ssid"], note, acc)

        prev_ssid = last.get("ssid")
        if prev_ssid != cur["ssid"] and last.get("connected") and cur["connected"]:
            # 同一帳戶內換 WiFi：不寫 disconnect/connect，避免時長被切斷
            db.add_event(now, "ssid_change", cur["ssid"],
                         "%s → %s" % (prev_ssid, cur["ssid"]), acc)
        elif prev_ssid != cur["ssid"]:
            if last.get("connected"):
                db.add_event(now, "disconnect", prev_ssid, "離開", acc)
            if cur["connected"]:
                db.add_event(now, "connect", cur["ssid"], "連上", acc)

        # 只要「上一輪或這一輪」有連到 WiFi 就計時，換 SSID 的空檔不中斷
        if cur["connected"] or last.get("connected"):
            gap = max(0, now - last.get("ts", now))
            online = min(float(gap), float(interval) * 2)
    elif cur["connected"]:
        db.add_event(now, "connect", cur["ssid"], "首次偵測到連線", acc)

    if rx_delta > 2 * 1024 ** 3 or tx_delta > 2 * 1024 ** 3:
        rx_delta = tx_delta = 0
        note = "增量異常，已略過"

    db.insert_sample(now, db.day_of(now), cur["ssid"], cur["iface"],
                     rx_delta, tx_delta, online, "collector", acc)
    db.set_meta("last", cur)
    db.set_meta("status", {**cur, "account_id": acc,
                           "rx_delta": rx_delta, "tx_delta": tx_delta,
                           "online_sec": online, "note": note})
    return {**cur, "account_id": acc, "rx_delta": rx_delta,
            "tx_delta": tx_delta, "online_sec": online, "note": note}
