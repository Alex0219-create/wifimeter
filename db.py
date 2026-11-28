"""資料層：所有紀錄只存在本機 SQLite，不上傳任何雲端。

v2 新增「帳戶」：不同 SSID、不同裝置都掛在同一個 account_id 下。
舊版資料庫會自動升級，既有紀錄歸入 default 帳戶，不會掉資料。
"""
import os
import sqlite3
import json
import time

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
DB_PATH = os.path.join(DATA_DIR, "wifi_meter.db")
DEFAULT_ACCOUNT = "default"

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  account_id   TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  created_ts   INTEGER NOT NULL,
  note         TEXT
);

CREATE TABLE IF NOT EXISTS samples (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  ts         INTEGER NOT NULL,
  day        TEXT    NOT NULL,
  ssid       TEXT    NOT NULL,
  iface      TEXT,
  rx_delta   INTEGER NOT NULL DEFAULT 0,
  tx_delta   INTEGER NOT NULL DEFAULT 0,
  online_sec REAL    NOT NULL DEFAULT 0,
  source     TEXT    NOT NULL DEFAULT 'collector',
  account_id TEXT    NOT NULL DEFAULT 'default',
  external_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_samples_ts  ON samples(ts);
CREATE INDEX IF NOT EXISTS idx_samples_day ON samples(day);
-- external_id 的 UNIQUE 索引移到 init_db 升級後再建（舊庫一開始沒有該欄位）

CREATE TABLE IF NOT EXISTS events (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  ts         INTEGER NOT NULL,
  kind       TEXT NOT NULL,
  ssid       TEXT,
  note       TEXT,
  account_id TEXT NOT NULL DEFAULT 'default',
  external_id TEXT
);
-- 帶 account_id 的索引移到 init_db 升級後再建（舊庫一開始沒有該欄位）

-- v2：裝置時長改由伺服端「懶結算」，客戶端不必送心跳
CREATE TABLE IF NOT EXISTS device_sessions_v2 (
  account_id  TEXT NOT NULL,
  day         TEXT NOT NULL,
  device_id   TEXT NOT NULL,
  device_name TEXT,
  online_sec  REAL    NOT NULL DEFAULT 0,
  rx_delta    INTEGER NOT NULL DEFAULT 0,
  tx_delta    INTEGER NOT NULL DEFAULT 0,
  updated_ts  INTEGER NOT NULL,
  PRIMARY KEY (account_id, day, device_id)
);

CREATE TABLE IF NOT EXISTS device_state (
  account_id  TEXT NOT NULL,
  device_id   TEXT NOT NULL,
  device_name TEXT,
  ssid        TEXT,
  online      INTEGER NOT NULL DEFAULT 0,
  since_ts    INTEGER NOT NULL,
  last_seen   INTEGER NOT NULL,
  PRIMARY KEY (account_id, device_id)
);

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);
"""


def connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    # 統一把回滾日誌放記憶體：相容 Windows / macOS / Linux 與各類網路磁碟、
    # 虛擬檔案系統（那些環境的 WAL / -journal 常出現 disk I/O error）。
    # 資料本體仍寫入 wifi_meter.db。想改用 WAL 可設環境變數 WIFI_METER_WAL=1。
    mode = "WAL" if os.environ.get("WIFI_METER_WAL") == "1" else "MEMORY"
    last_err = None
    for attempt in range(3):
        con = None
        try:
            con = sqlite3.connect(DB_PATH, timeout=15)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=%s" % mode)
            con.execute("PRAGMA busy_timeout=15000")
            return con
        except sqlite3.DatabaseError as e:
            last_err = e
            if con is not None:
                try:
                    con.close()
                except Exception:
                    pass
            time.sleep(0.2 * (attempt + 1))
    raise last_err


def _columns(con, table):
    return {r["name"] for r in con.execute("PRAGMA table_info(%s)" % table)}


def init_db():
    with connect() as con:
        con.executescript(SCHEMA)
        # --- 舊版升級 ---
        if "account_id" not in _columns(con, "samples"):
            con.execute("ALTER TABLE samples ADD COLUMN account_id TEXT NOT NULL DEFAULT 'default'")
        if "account_id" not in _columns(con, "events"):
            con.execute("ALTER TABLE events ADD COLUMN account_id TEXT NOT NULL DEFAULT 'default'")
        # v3：手機同步用的冪等 ID（重複上傳不會灌兩倍）
        if "external_id" not in _columns(con, "samples"):
            con.execute("ALTER TABLE samples ADD COLUMN external_id TEXT")
        if "external_id" not in _columns(con, "events"):
            con.execute("ALTER TABLE events ADD COLUMN external_id TEXT")
        # 舊 device_sessions 搬進 v2
        old = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='device_sessions'"
        ).fetchone()
        if old:
            con.execute(
                "INSERT OR IGNORE INTO device_sessions_v2 "
                "(account_id,day,device_id,device_name,online_sec,rx_delta,tx_delta,updated_ts) "
                "SELECT 'default',day,device_id,device_name,online_sec,rx_delta,tx_delta,updated_ts "
                "FROM device_sessions"
            )
        con.execute(
            "INSERT OR IGNORE INTO accounts(account_id,display_name,created_ts,note) "
            "VALUES(?,?,?,?)",
            (DEFAULT_ACCOUNT, "我的帳戶", int(time.time()), "預設帳戶：所有 WiFi 與裝置共用"),
        )
        # 欄位已補齊，現在建索引才不會在舊庫上升級失敗
        con.execute("CREATE INDEX IF NOT EXISTS idx_samples_acc ON samples(account_id, ts)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_events_acc ON events(account_id, id)")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_samples_ext "
                    "ON samples(external_id) WHERE external_id IS NOT NULL")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_events_ext "
                    "ON events(external_id) WHERE external_id IS NOT NULL")
        row = con.execute("SELECT value FROM meta WHERE key='active_account'").fetchone()
        if not row:
            con.execute("INSERT INTO meta(key,value) VALUES('active_account',?)",
                        (json.dumps(DEFAULT_ACCOUNT),))


def active_account():
    return get_meta("active_account", DEFAULT_ACCOUNT) or DEFAULT_ACCOUNT


def get_meta(key, default=None):
    with connect() as con:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return default


def set_meta(key, value):
    with connect() as con:
        con.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )


def list_accounts():
    with connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT account_id, display_name, created_ts, note FROM accounts ORDER BY created_ts")]


def ensure_account(account_id, name=None):
    account_id = str(account_id or DEFAULT_ACCOUNT)[:64]
    with connect() as con:
        con.execute(
            "INSERT OR IGNORE INTO accounts(account_id,display_name,created_ts,note) "
            "VALUES(?,?,?,?)",
            (account_id, name or account_id, int(time.time()), ""),
        )
    return account_id


def set_active_account(account_id):
    account_id = ensure_account(account_id)
    set_meta("active_account", account_id)
    return account_id


def insert_sample(ts, day, ssid, iface, rx_delta, tx_delta, online_sec,
                  source="collector", account_id=None):
    with connect() as con:
        con.execute(
            "INSERT INTO samples(ts,day,ssid,iface,rx_delta,tx_delta,online_sec,source,account_id) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (ts, day, ssid, iface, int(rx_delta), int(tx_delta), float(online_sec),
             source, account_id or active_account()),
        )


def insert_samples(rows, account_id=None):
    """批次寫入（手機同步用），以 external_id 去重，重複上傳不會灌兩倍。

    row 為 dict：ts, day?, ssid, rx_delta, tx_delta, online_sec,
                 external_id?, account_id?, source?
    回傳 (寫入筆數, 收下的 external_id 列表, 實際寫入的列)。
    """
    default_acc = account_id or active_account()
    accepted_ids, accepted = [], []
    with connect() as con:
        for r in rows:
            eid = str(r.get("external_id") or "")[:96] or None
            if eid:
                hit = con.execute(
                    "SELECT 1 FROM samples WHERE external_id=?", (eid,)).fetchone()
                if hit:
                    continue
            acc = str(r.get("account_id") or default_acc)[:64]
            ts = int(r.get("ts") or time.time())
            day = str(r.get("day") or day_of(ts))
            ssid = str(r.get("ssid") or "(裝置上報)")[:128]
            rx = max(0, int(r.get("rx_delta") or 0))
            tx = max(0, int(r.get("tx_delta") or 0))
            sec = max(0.0, float(r.get("online_sec") or 0))
            src = str(r.get("source") or "device:sync")[:64]
            try:
                con.execute(
                    "INSERT INTO samples"
                    "(ts,day,ssid,iface,rx_delta,tx_delta,online_sec,source,account_id,external_id) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (ts, day, ssid, "device", rx, tx, sec, src, acc, eid))
            except sqlite3.IntegrityError:
                continue       # 同時另一路寫入同一 ID，略過即可
            if eid:
                accepted_ids.append(eid)
            accepted.append({"ts": ts, "day": day, "ssid": ssid,
                             "rx": rx, "tx": tx, "sec": sec, "acc": acc})
    return len(accepted), accepted_ids, accepted


def insert_events(rows, account_id=None):
    """同步手機端連線事件（同樣冪等）。"""
    default_acc = account_id or active_account()
    ids = []
    with connect() as con:
        for r in rows:
            eid = str(r.get("external_id") or "")[:96] or None
            if eid and con.execute(
                    "SELECT 1 FROM events WHERE external_id=?", (eid,)).fetchone():
                continue
            con.execute(
                "INSERT INTO events(ts,kind,ssid,note,account_id,external_id) "
                "VALUES(?,?,?,?,?,?)",
                (int(r.get("ts") or time.time()), str(r.get("kind") or "connect")[:32],
                 str(r.get("ssid") or "")[:128], str(r.get("note") or "")[:128],
                 str(r.get("account_id") or default_acc)[:64], eid))
            if eid:
                ids.append(eid)
    return len(ids), ids


def add_event(ts, kind, ssid, note="", account_id=None):
    with connect() as con:
        con.execute(
            "INSERT INTO events(ts,kind,ssid,note,account_id) VALUES(?,?,?,?,?)",
            (ts, kind, ssid, note, account_id or active_account()),
        )


def upsert_device(ts, day, device_id, device_name, online_sec=0,
                  rx_delta=0, tx_delta=0, account_id=None):
    acc = account_id or active_account()
    with connect() as con:
        con.execute(
            "INSERT INTO device_sessions_v2"
            "(account_id,day,device_id,device_name,online_sec,rx_delta,tx_delta,updated_ts) "
            "VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(account_id,day,device_id) DO UPDATE SET "
            " device_name=excluded.device_name,"
            " online_sec=device_sessions_v2.online_sec+excluded.online_sec,"
            " rx_delta=device_sessions_v2.rx_delta+excluded.rx_delta,"
            " tx_delta=device_sessions_v2.tx_delta+excluded.tx_delta,"
            " updated_ts=excluded.updated_ts",
            (acc, day, device_id, device_name, float(online_sec),
             int(rx_delta), int(tx_delta), ts),
        )


def session_event(ts, device_id, device_name, event, ssid=None,
                  from_ssid=None, account_id=None, idle_after=900):
    """事件驅動：只記「連上 / 切換 / 離開」，時長由伺服端用時間差懶結算。

    手機一整天大概只會呼叫 2~10 次，不需要任何輪詢或常駐 Service。
    """
    acc = account_id or active_account()
    now = int(ts)

    def ev(con, kind, name, note):
        con.execute(
            "INSERT INTO events(ts,kind,ssid,note,account_id) VALUES(?,?,?,?,?)",
            (now, kind, name, note, acc))

    with connect() as con:
        row = con.execute(
            "SELECT * FROM device_state WHERE account_id=? AND device_id=?",
            (acc, device_id)).fetchone()

        if row and row["online"]:
            gap = max(0, min(now - row["since_ts"], idle_after))
            if gap:
                _accrue(con, acc, day_of(row["since_ts"]), device_id,
                        row["device_name"], gap)

        if event == "disconnect":
            con.execute(
                "UPDATE device_state SET online=0,last_seen=?,since_ts=? "
                "WHERE account_id=? AND device_id=?",
                (now, now, acc, device_id))
            if row:
                ev(con, "disconnect", ssid or row["ssid"], device_name or device_id)
        else:
            con.execute(
                "INSERT INTO device_state"
                "(account_id,device_id,device_name,ssid,online,since_ts,last_seen) "
                "VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(account_id,device_id) DO UPDATE SET "
                " device_name=excluded.device_name, ssid=excluded.ssid,"
                " online=1, since_ts=excluded.since_ts, last_seen=excluded.last_seen",
                (acc, device_id, device_name, ssid, 1, now, now))
            if event == "ssid_change":
                ev(con, "ssid_change", ssid,
                   "%s → %s" % (from_ssid or "?", ssid or "?"))
            elif not row or not row["online"]:
                ev(con, "connect", ssid, device_name or device_id)


def accrue_online(now=None, idle_after=900):
    """任何一次讀報表時順手結算：在線裝置補上從 since_ts 到現在的時長。
    超過 idle_after 沒訊號就自動視為離線（避免手機被直接砍掉還一直計時）。
    """
    now = int(now or time.time())
    with connect() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT * FROM device_state WHERE online=1")]
        for r in rows:
            gap = now - r["since_ts"]
            if gap <= 0:
                continue
            if gap > idle_after:
                # 只補到 idle_after，然後標離線
                _accrue(con, r["account_id"], day_of(r["since_ts"]),
                        r["device_id"], r["device_name"], idle_after)
                con.execute(
                    "UPDATE device_state SET online=0,last_seen=?,since_ts=? "
                    "WHERE account_id=? AND device_id=?",
                    (now, now, r["account_id"], r["device_id"]))
            else:
                _accrue(con, r["account_id"], day_of(r["since_ts"]),
                        r["device_id"], r["device_name"], gap)
                con.execute(
                    "UPDATE device_state SET since_ts=?,last_seen=? "
                    "WHERE account_id=? AND device_id=?",
                    (now, now, r["account_id"], r["device_id"]))


def _accrue(con, acc, day, device_id, name, sec):
    # 跨午夜：把時長拆到所屬日期
    con.execute(
        "INSERT INTO device_sessions_v2"
        "(account_id,day,device_id,device_name,online_sec,rx_delta,tx_delta,updated_ts) "
        "VALUES(?,?,?,?,?,0,0,?) "
        "ON CONFLICT(account_id,day,device_id) DO UPDATE SET "
        " online_sec=device_sessions_v2.online_sec+excluded.online_sec,"
        " updated_ts=excluded.updated_ts",
        (acc, day, device_id, name or device_id, float(sec), int(time.time())))


def delete_demo():
    with connect() as con:
        con.execute("DELETE FROM samples WHERE source='demo'")
        con.execute("DELETE FROM events WHERE note LIKE '%演示%'")


def day_of(ts=None):
    return time.strftime("%Y-%m-%d", time.localtime(ts if ts is not None else time.time()))
