# 每日訓練與投資簡報（加密手機 PWA）

整合 **Garmin Connect 6 天循環運動建議** ＋ **台股大盤／三大法人買賣超／漲跌研判** ＋ **SpaceX (`SPCX`) & 輝達 (`NVDA`) `$10` 階梯網格追蹤** ＋ **當日焦點新聞**。

- 所有個人健康與投資數據在寫入倉庫前皆以 **AES-256-GCM（PBKDF2-SHA256）** 加密成 `docs/data.enc.json`，公開託管於 GitHub Pages 也不會外洩個資。
- 透過 GitHub Actions 每天台灣時間 **`08:30` / `15:15` / `22:30`** 自動同步 3 次（亦可於 GitHub App 手動觸發）。

## 上線設定步驟（僅需 3 步驟）

### 1. 設定 GitHub Repository Secrets
前往倉庫 **Settings → Secrets and variables → Actions → New repository secret**，新增以下 4 個密鑰：

| Secret 名稱 | 說明 |
| :--- | :--- |
| `DASHBOARD_PASSCODE` | 手機 App 解鎖密碼（與資料加密金鑰相同） |
| `GARMIN_EMAIL` | Garmin Connect 帳號 Email |
| `GARMIN_PASSWORD` | Garmin Connect 密碼 |
| `GARMIN_TOKENSTORE_B64` | 預先登入的 OAuth Token 壓縮編碼（避免雲端重登觸發驗證） |

### 2. 開啟 GitHub Pages
前往 **Settings → Pages**：
- **Source**：`Deploy from a branch`
- **Branch**：`main` ／ 資料夾選 **`/docs`** → Save

約 1 分鐘後即可透過 `https://<你的帳號>.github.io/<倉庫名>/` 開啟。

### 3. 加到手機主畫面變獨立 App（不再開新分頁）
- **iPhone (Safari)**：開啟網址 → 點下方「分享」圖示 → **加入主畫面**
- **Android (Chrome)**：開啟網址 → 點右上角選單 → **安裝應用程式 / 加入主畫面**
- 首次打開輸入解鎖密碼後即自動記住在本機，日後點桌面圖示直接全螢幕進入。
