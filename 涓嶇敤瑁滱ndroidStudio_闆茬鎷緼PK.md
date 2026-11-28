# 不用裝 Android Studio，也能拿到 APK

我這邊沒有 Android 建置與簽章環境，所以**沒辦法直接塞一個 `.apk` 給你**。
但「差的那一步」可以用免費的雲端建置補上：你不用裝任何軟體、不用寫 code、不用準備簽章金鑰。

> `.apk` 一定要經過「編譯 → 簽章」才能被手機安裝，這一步跳不過。
> 自己用的 **debug 版**不用你提供金鑰，建置工具會自動簽，手機可直接裝。

---

## 大約 5 分鐘，全程用手機也能做

### 1. 開一個 GitHub 倉庫
手機瀏覽器開 github.com → 登入 → `＋` → **New repository**
- 名字隨便，例如 `wifi-meter`
- 選 **Public**（私有倉庫也能跑 Actions，但免費額度較少）
- **不用**勾 README、.gitignore、license

### 2. 上傳檔案
在倉庫頁點 **Add file → Upload files**，把壓縮包**解壓後的全部內容**拖進去：

```
android-app/                      ← 原封不動整個資料夾
wifi-meter/
README.md
不用裝AndroidStudio_雲端拿APK.md
WiFi用量記錄器_免編譯版.html
```

⚠️ **別上傳 zip 本身，也別多包一層資料夾**；上面這些要直接躺在倉庫根目錄。

**`.github` 那個檔案請分開用另一個方式建**（瀏覽器拖隱藏資料夾常被忽略，這是 Actions 找不到工作流程最常見的原因）：
1. 先完成上面的 **Upload files → Commit changes**
2. 回倉庫頁點 **Add file → Create new file**
3. 檔名欄貼入完整路徑：`.github/workflows/build-apk.yml`（GitHub 會自動建資料夾）
4. 點開我給的 `build-apk.yml` 檔 → 全選複製 → 貼進編輯區 → **Commit changes**

認明最後倉庫根目錄要長這樣：`android-app/`、`wifi-meter/`、`.github/`、幾個 `.md` 與 `.html`。

### 3. 讓它跑一次
倉庫頁 → **Actions** → 左邊選「**產出 APK**」→ 右邊 **Run workflow** → 再點一次 **Run workflow**。
（如果剛上傳時 `push` 已自動觸發，也可以直接等它跑完，通常是綠色勾勾）

首次約 3～6 分鐘：會下載 JDK、Android SDK 34、Gradle 8.2、Kotlin 與 WorkManager。

### 4. 下載 APK
點進那次執行 → 頁面最下面 **Artifacts** → 點 `wifi-meter-apk` 下載。
下載得到的是一個 zip，解開裡面的 **`app-debug.apk`** 才是安裝檔。

### 5. 裝到手機
把 `app-debug.apk` 點開 → 系統問「**允許安裝未知來源應用程式**」時放行 → 完成。
首次開啟給定位權限（讀 WiFi 名稱用），就能看到「手機單機運行」。

---

## 常見卡點

| 狀況 | 怎麼辦 |
|---|---|
| Actions 裡找不到「產出 APK」 | 用 **Create new file** 重建 `.github/workflows/build-apk.yml`（別用拖的），或檢查有沒有多包一層資料夾 |
| 紅色失敗、說找不到 Gradle wrapper | 工作流程已直接用 Gradle 8.2 本體編譯，不該出現；若出現請重跑一次 |
| 下載後是 `.zip` 不是 `.apk` | GitHub 會把 artifact 打包成 zip，解開就有 `app-debug.apk` |
| 手機說「解析套件錯誤」 | APK 沒傳完整，重下再裝一次 |
| 手機說「應用程式未安裝」 | 先移除舊版（若裝過同包名其他版本），或改用檔案管理員開啟 |

---

## 隱私與版本

- 上傳到 GitHub 的**只有原始碼**，不含任何用量資料；你的流量紀錄全程只在手機本機
- 不想公開原始碼就把倉庫設 **Private**，Actions 一樣能跑
- 版本對應已釘死（AGP 8.2.2 / Gradle 8.2 / Kotlin 1.9.22 / compileSdk 34），別在工作流程裡任意升級其中一個
- 這個 APK 是 **debug 簽章**，適合自己用；要上架商店才需要你自己的正式金鑰

---

## 還是嫌麻煩？

直接用 **`WiFi用量記錄器_免編譯版.html`**：下載 → Chrome 開啟 → 「加到主畫面」，零編譯、零安裝、零上傳。
差別只在：流量要手動抄表、頁面沒開的期間不算時長。

願意走上面 5 步換到的就是：**真實流量自動記、不用開頁面、可選與電腦合併帳戶**。
