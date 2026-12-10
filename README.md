<p align="center">
  <img src="frontend/public/ownsei-logo-dark.webp" alt="Ownsei 淺藍色標誌" width="96">
</p>

<h1 align="center">Ownsei</h1>

Ownsei 使用 Haas JA 將日語音聲轉錄成帶時間戳的逐字稿，再由 Index-Nailong 9B 參照日文前後文翻譯成中文或英文。你可以指定翻譯風格，並用專案術語表統一人名和稱謂。
轉錄與翻譯皆在本地執行，並透過 Vulkan 加速，支援 NVIDIA、AMD 和 Intel 各家的顯卡（VRAM 需 8 GB 以上）。

v0.3.0 採用 Tauri 2 桌面介面。音檔或作品目錄可直接拖入專案，任務執行中關閉視窗時可選擇繼續處理，再開啟 Ownsei 即可回到同一個任務。介面與字幕語言可分開選擇。繁體中文、簡體中文與英文字幕各有可編輯的翻譯風格，日英術語表獨立保存。

**[下載 Windows 安裝檔](https://github.com/ribeye0/ownsei/releases/download/v0.3.0/Ownsei-0.3.0-windows-x64-vulkan-setup.exe)** · **[下載 Linux AppImage](https://github.com/ribeye0/ownsei/releases/download/v0.3.0/Ownsei-0.3.0-linux-x64-vulkan.AppImage)** · [版本紀錄](https://github.com/ribeye0/ownsei/releases) · [English quick start](#english-quick-start)

## 使用說明

| 平台 | 桌面版發布檔 | 啟動方式 |
| --- | --- | --- |
| Windows 10／11 x64 | `Ownsei-0.3.0-windows-x64-vulkan-setup.exe` | 執行安裝檔，從開始功能表開啟 Ownsei |
| Linux x86-64（glibc 2.38 以上） | `Ownsei-0.3.0-linux-x64-vulkan.AppImage` | 放在可寫入的目錄，賦予執行權限後開啟 |

桌面包已內建 Python 與 Vulkan 推理引擎。首次下載基本模型建議預留 12–15 GiB。Linux 請先安裝 FFmpeg，確認系統能執行 `ffmpeg` 與 `ffprobe`。

1. 開啟桌面版 Ownsei，在「模型管理與環境檢查」點「準備基本組合」，下載 FireRedVAD、Haas JA F16 與預設翻譯模型 Index NativeLong 9B · Q5_K_M。
2. 新增專案，匯入音檔或作品目錄。選一條音軌點「處理音軌」，或用「批量處理」勾選多條音軌，一次轉錄與翻譯。
3. 處理完成後，點「匯出字幕」，選擇格式、語言與儲存位置。需要核對時，可在逐字稿搜尋原文或譯文，點時間戳回聽原音。

點左上角的版本號開啟「關於 Ownsei」，可檢查新版並下載對應平台的更新包。下載時可關閉「關於」繼續使用，稍後再按「安裝並重新啟動」。更新沿用目前的安裝位置、工作區與模型庫。從 v0.2.x 升級請先下載桌面版，再從「設定 → 工作區與版本」選用原有工作區。

### English quick start

Download the Windows x64 installer or Linux x64 AppImage from [GitHub Releases](https://github.com/ribeye0/ownsei/releases). Allow 12–15 GiB for the initial setup and essential models. On Linux, make the AppImage executable and keep it in a writable directory. Click the version number to check for updates. You can keep working during the download and choose **Install and Restart** when ready.

1. Open **Settings → Appearance & language → Interface language → English**. The default follows the system language.
2. In **Model management**, click **Download essential models** to install FireRedVAD, Haas JA F16 and Index NativeLong 9B. Create a project and import your Japanese audio.
3. Open **Process track** or **Batch processing**, set **Subtitle language** to **English**, then start. With an existing Japanese transcript, choose **Translate only**. NativeLong 9B (Q5 or Q4) and Index-Translate 9B support English. The ASMR SFT48 and S2TT models support Chinese.
4. In **Export subtitles**, select the English translation and choose **Selected translation** or the Japanese-first bilingual option. Enable language tags to add `.en` to the filename.

For an existing transcript, the CLI equivalent is `ownsei translate /path/to/project --target-language en`.

## 架構

Haas JA 先將日語音訊轉成帶時間戳的逐字稿，再由 Index-Nailong 9B 參照前後台詞、術語表和風格指引翻譯成中文或英文字幕。

<p align="center">
  <a href="docs/architecture.svg"><img src="docs/architecture.svg" alt="Ownsei 架構：語音區段偵測、日文轉錄、上下文翻譯與字幕匯出" width="900"></a>
</p>

## 特色

- **日中、日英雙語字幕**　同一份日文逐字稿可分別產生中文和英文譯本，共用時間軸。匯出時可選原文、所選譯文，或日文在上的雙語字幕。
- **一套 Vulkan 後端支援三家顯卡**　NVIDIA、AMD 與 Intel 顯卡都使用 Vulkan 發布包。有支援 Vulkan 的顯示驅動即可執行 GPU 推理，無須配對 CUDA 版本、安裝 ROCm 或 PyTorch。
- **全局與專案術語表**　常用詞的譯法可跨作品沿用，角色名、暱稱或作品專有名詞則放在專案內。術語可逐項啟用或停用。
- **Haas JA 原生輸出時間戳**　這個 616M 參數的日語辨識模型在轉錄時一併輸出時間資訊。Ownsei 可直接建立能逐句回聽的日文字幕，省去額外的對齊模型。

## 方法

### 語音切分與轉錄

1. **音訊前處理**　FFmpeg 將輸入音軌轉為 16 kHz、單聲道、16-bit PCM，供語音偵測與轉錄共用。同一音軌有 WAV 與 MP3 兩種版本時，目錄匯入優先選用 WAV。
2. **語音切分**　預設用 FireRedVAD 與 ncnn 在 CPU 上偵測語音區段。判定門檻、分句靜音長度與區段前後保留時間均可調整，也可改用固定時間窗。
3. **日文轉錄**　speech.cpp 透過 Vulkan 執行 Haas JA，將各區段的辨識結果與時間戳換算到原音軌的時間軸。模型預設為 F16，也提供較省顯存的 Q8_0。

### 上下文翻譯

翻譯時，Ownsei 會提供待譯句前後的日文台詞，並套用你設定的風格指引與術語表。日文逐字稿獨立保存，方便你用同一條音軌切換模型、重譯或比較譯文。

- **文字翻譯選項**　使用 NativeLong 9B（預設 Q5_K_M，另可選 Q4_K_M）時，每批最多翻譯 64 句。容量足夠時，模型可參照整條音軌的日文。超出預算時，先移除較早的翻譯紀錄，再取待譯句前後的連續日文。上下文上限預設為 64K tokens，可在 8K 到 256K 間分級選擇。
- **跨批一致性**　NativeLong 預設參照先前已完成的原文與譯文。使用 Index-Translate 系列時，可由當次選用的翻譯模型整理人物譯名，並優先採用你指定的術語。

### 模型介紹

- **Index-Nailong 9B（預設）**　在介面顯示為「Index NativeLong 9B · Q5_K_M」。模型讀取 Haas JA 產生的日文逐字稿，翻譯時可參照前後台詞與前批譯文。
- **Index Translate ASMR 9B**　將日文逐字稿翻成繁體中文字幕。這款文字模型以 Index-Translate 9B 為基礎，使用日語音聲台詞與人工翻譯的字幕微調，著重角色口吻、成人向用詞與字幕標點。[Hugging Face 模型卡](https://huggingface.co/yzk9/index-translate-asmr-9B)
- **Ownsei-ASMR-S2TT**　專為日語 ASMR 與音聲作品訓練。Haas-ja 讀取當句音訊，Q-Former 將語音特徵傳給 Nailong 9B，讓翻譯同時參照角色的語氣和日文逐字稿，產生繁體或簡體中文字幕。**當待翻譯片段切的比較零碎時此模型會經常輸出重複意思的語句，翻譯品質也未有顯著提升，算是我個人實驗模型，除了好奇以外沒有必要使用。**[Hugging Face 模型卡](https://huggingface.co/yzk9/Ownsei-ASMR-S2TT-ja-zh-v1)

### 字幕輸出

每句譯文沿用對應日文的時間戳，可搜尋、回聽與校訂。匯出可選日文、所選譯文或雙語，支援 VTT、SRT、LRC、ASS、TXT 與 JSONL。字幕預設沿用音檔名稱，例如 `01 プロローグ.wav` 對應 `01 プロローグ.vtt`，可存至音檔目錄或其下的 `sub/`。

## 介面截圖

<p align="center">
  <a href="docs/screenshots/batch-progress.webp"><img src="docs/screenshots/batch-progress.webp" alt="批量處理主介面" width="900"></a>
</p>

<p align="center">
  <a href="docs/screenshots/bilingual-player.webp"><img src="docs/screenshots/bilingual-player.webp" alt="雙語播放器" width="900"></a>
</p>

<p align="center">
  <a href="docs/screenshots/desktop-settings.webp"><img src="docs/screenshots/desktop-settings.webp" alt="桌面版的設定頁，可搜尋選項或依分類瀏覽" width="900"></a>
</p>

## 設定檔與模型存放位置

| 用途 | Linux 預設 | Windows 預設 |
| --- | --- | --- |
| 桌面工作區 | `~/.local/share/ownsei/workspace/` | `%LOCALAPPDATA%\ownsei\workspace\` |
| 設定檔 | `~/.config/ownsei/` | `%APPDATA%\ownsei\` |
| 模型 | `~/.local/share/ownsei/models/` | `%LOCALAPPDATA%\ownsei\models\` |
| 下載快取 | `~/.cache/ownsei/` | `%LOCALAPPDATA%\ownsei\cache\` |

Linux 支援 `XDG_CONFIG_HOME`、`XDG_DATA_HOME` 與 `XDG_CACHE_HOME`。模型庫可在「模型管理與環境檢查」選擇或搬移，實際路徑以介面顯示為準。

設定目錄中的 `interface.json` 儲存介面偏好，`global-preferences.json` 儲存全局術語。`storage.json` 記錄自訂模型庫位置，Linux 位於設定目錄，Windows 位於 `%LOCALAPPDATA%\ownsei\`。專案、逐字稿與譯文保存在工作區。

要沿用舊工作區，先關閉使用它的 Ownsei，再到「設定 → 工作區與版本 → 選用既有工作區」選擇含 `index.db` 的資料夾，重新啟動後生效。Windows 可從系統的「已安裝的應用程式」解除安裝。Linux 可直接移除 AppImage。模型、設定及工作區各自存放於上表的目錄。

## 開發

桌面殼層位於 `src-tauri/`。桌面版與瀏覽器版共用 React 工作區（`frontend/src/App.tsx`）和本機 FastAPI 服務。Linux 從原始碼啟動需 Python 3.12、Node.js 與 npm。

後端從 `src/onsei/api.py` 掛載路由。專案與匯入看 `api_projects.py`，任務進度與日誌看 `api_jobs.py`，字幕與版本看 `api_results.py`，播放與匯出看 `api_media.py`。工作區索引由 `project_registry.py` 管理，各專案的 SQLite 結構升級集中在 `schema.py`。

```sh
bash ownsei.sh         # 從原始碼啟動瀏覽器版
bash scripts/check.sh  # 執行檢查、測試與前端建置
```

### Tauri 2 桌面版

從原始碼啟動需先準備現有的 Python 3.12 環境及推理引擎，以及 Rust 和本機的 [Tauri 2 建置依賴](https://v2.tauri.app/start/prerequisites/)。

```sh
npm --prefix frontend ci
npm --prefix frontend run build
cargo run --locked --manifest-path src-tauri/Cargo.toml
```

製作桌面包時，在目標平台準備 Vulkan 引擎及其 S2TT 擴充。若尚未編譯擴充，執行 `uv run --locked --group s2tt-build python scripts/build_s2tt_vulkan.py`。接著用專案環境的 Python 執行以下命令。Linux 打包需要 patchelf、GStreamer 的開發檔、音訊播放外掛及 libav 外掛，Windows 請使用 Visual Studio 開發者終端機。

```sh
python scripts/stage_desktop.py --bundle
```

Linux 產出 AppImage，Windows 產出 NSIS 安裝包。包內包含 Python 與 Vulkan 推理引擎，模型由「模型管理」下載。桌面版從 GitHub Releases 取得同平台安裝檔，依發行資產的 SHA-256 校驗。Linux 以原路徑更換 AppImage，Windows 由安裝程式就地升級。

## License

Ownsei 採用 [MIT](LICENSE)。隨附的 [llama.cpp](third_party/llama.cpp-LICENSE) 與 [speech.cpp](third_party/speech.cpp-LICENSE) 也採用 MIT。其他元件與模型授權見[第三方聲明](THIRD_PARTY_NOTICES.md)。
