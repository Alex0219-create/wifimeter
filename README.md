# WiFi 用量記錄器 · 電腦端（v3 選配）

> **手機現在可以單獨跑了**：完整 Android 專案在上一層 [`android-app/`](../android-app/README.md)。
> 這個資料夾是**選配的電腦端**：自己採集 Windows 網卡流量，並可接收手機 App 的同步，
> 讓兩邊資料合進**同一個帳戶**。

```
Windows 電腦  ← 每 30 秒讀網卡 / 存 SQLite / 開網頁
     ▲ 選配：手機只在「充電 + WiFi + 約一天一次」批量補傳
Android App   ← 平時完全獨立，沒開電腦也照記照樣看報表
```

---

## 一、啟動

**Windows**：裝 Python 3.9+ → 解壓 → 雙擊 **`啟動_Windows.bat`**
（自動裝 `psutil`、載入 45 天演示數據；防火牆放行 Python 私人網路）

**macOS / Linux**：`./start.command` 或
```bash
pip3 install psutil && python3 seed_demo.py && python3 run.py
```

啟動後會印出：
```
本機：   http://127.0.0.1:8765
手機：   http://192.168.x.x:8765     ← App「本機設定」貼這個
```

| 參數 | 用途 |
|---|---|
| `--power-save` | 採集 60 秒、網頁前景 120 秒 |
| `--interval 60` | 自訂採集秒數（預設 30） |
| `--port 9000` / `--no-collector` | 改埠號 / 只開網頁 |
| `--demo` / `--verbose` | 演示數據 / 即時印出增量 |

移除演示：`python seed_demo.py --remove`

---

## 二、跟手機 App 合併（選配）

1. 手機連**同一個 WiFi**，App 底部「本機設定」貼上 `http://192.168.x.x:8765` → 儲存
2. 之後手機在**充電＋連 WiFi**時，約一天一次 POST `/api/ingest_batch`
3. 每筆帶 `external_id` 與 `account_id`，電腦端用 UNIQUE 索引去重：
   **重傳、重試、按兩次「立即同步」都不會灌兩倍**
4. 連不到電腦時手機會留著 `synced=0`，下次再試，資料不會丟

兩邊都用 `default` 帳戶，所以換過幾個 WiFi、資料來自手機還是電腦，都累進同一份總量。
沒設網址時 App 一個封包都不發，電腦端完全不需要存在。

---

## 三、省電設計

| | 舊版 v1 | v2 / v3 |
|---|---|---|
| 手機心跳 | 4,320 次/天 | **約 2–10 次/天** |
| 採集喚醒 | 17,280 次/天 | 2,880（極省電 1,440） |
| 網頁背景 | 照樣輪詢 | **完全不發請求** |

時長改由「讀報表時用時間差懶結算」，手機送一次狀態就能睡著；頁面關閉用 `sendBeacon`，
萬一被直接砍掉，**15 分鐘**沒訊號自動視為離線。流量用累計位元組取差值，
所以採集從 5 秒降到 30／60 秒不會少算，代價只是換 WiFi 那一瞬間的歸屬誤差變大一點。

---

## 四、帳戶：換 WiFi 不拆帳

- SSID 只是分組維度，不是帳戶；換 A→B 記 `ssid_change`，**連續時長不被切斷**
- 「帳戶全部」頁籤：累計總量、用過幾個 WiFi、切換幾次、活躍幾天
- 可點「＋」新增「出差」等第二帳戶並切換；舊資料不動
- CSV 開頭帶帳戶名與累計，UTF-8 BOM，Excel 直接開不亂碼
- **舊版資料庫自動升級**：v1 → v2（account_id）→ v3（external_id），既有紀錄全歸入 `default`，實測不掉資料

---

## 五、資料與精度

**存什麼**：每輪 `bytes_recv / bytes_sent` 差值、SSID、日期、連線時長、連上／換 WiFi／離開／計數器歸零事件。全部在 `data/wifi_meter.db`。

**限制**
- 計的是該網卡**所有 App 加總**，無法拆到單一 App
- 重開機、網卡停用會讓計數器歸零 → 跳過該次差值並記 `reset`，不灌假流量
- 沒連 WiFi 標 `(未連 WiFi / 有線)`，不計連線時長，但有線流量仍會記
- `0.0.0.0:8765` 對區網開放，只在自家／可信 WiFi 用，別暴露到公網
- 電腦端與手機端的資料都**不上傳雲端、不傳第三方**

---

## 六、API

| 方法 | 路徑 | 說明 |
|---|---|---|
| GET | `/api/summary?range=today\|7d\|month\|30d\|year\|all` | 總量、帳戶總覽、依 SSID、每日序列、裝置、事件 |
| GET | `/api/export.csv?range=month` | CSV（含帳戶累計） |
| GET | `/api/status` / `/api/power` / `/api/account` | 採集器狀態 / 省電參數 / 帳戶列表 |
| POST | `/api/account` | `{"account_id":"trip","name":"出差","activate":true}` |
| POST | `/api/session` | `{"event":"connect\|ssid_change\|disconnect","id":"...","name":"...","ssid":"..."}` |
| POST | `/api/heartbeat` | 舊版心跳，自動轉成一次 connect |
| POST | `/api/ingest` | 單筆流量（舊版相容） |
| POST | `/api/ingest_batch` | 手機同步：`{"device":"this_phone","samples":[{ts,day,ssid,rx_delta,tx_delta,online_sec,external_id,account_id}],"events":[...]}` |

`/api/ingest_batch` 回傳 `{"ok":true,"written":N,"events_written":M,
"accepted_ids":[...],"accepted_event_ids":[...]}`，App 依這兩個清單把自己標成已同步。

---

## 七、常見狀況

**手機連不上**：同一 WiFi（別用訪客網路／AP 隔離）、防火牆放行 Python、IP 重開 `run.py` 會重新印出。

**數字一直 0**：這台電腦沒有無線網卡時會退回第一張實體網卡並標「未連 WiFi」；可在 `core.py` 的 `wifi_counters()` 指定介面。

**時長多算了**：裝置被強制砍掉沒送 `disconnect`，最多多算 15 分鐘；改 `server.py` 的 `IDLE_AFTER` 可調短。

**開機自動跑**：Windows 把 bat 捷徑放進「啟動」資料夾；macOS/Linux 用 systemd / launchd 指到 `python3 run.py --power-save`。
