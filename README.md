<p align="center">
  <img src="frontend/public/ownsei-logo-dark.webp" alt="Ownsei 淺藍色標誌" width="96">
</p>

<h1 align="center">Ownsei</h1>

Ownsei 使用 Haas JA 將日語音聲轉錄成帶時間戳的逐字稿，再由 Index-Nailong 9B 參照日文前後文翻譯成中文。你可以指定翻譯風格，並用專案術語表統一人名和稱謂。
轉錄與翻譯皆在本地執行，並透過 Vulkan 加速，支援 NVIDIA 、AMD 和 Intel 各家的顯卡（VRAM 需 8GB 以上）。

支援簡體中文與繁體中文，有專門設定獨立的 prompts，並允許分別修改。

**[下載 Linux／Windows Vulkan 版](https://github.com/ribeye0/ownsei/releases)**

## 使用說明

| 平台 | 發布檔 | 解壓後啟動 |
| --- | --- | --- |
| Windows 10／11 x64 | `ownsei-版本號-windows-x64-vulkan.zip` | 雙擊 `Ownsei.cmd` |
| Linux x86-64（glibc 2.38 以上） | `ownsei-版本號-linux-x64-vulkan.tar.gz` | 執行 `bash ownsei.sh` |

首次安裝與下載基本模型建議預留 12–15 GiB。Linux 另需 curl、FFmpeg 與 ffprobe。

1. 解壓後啟動 Ownsei，首次執行會安裝 Python 環境並開啟網頁介面。在「模型管理與環境檢查」點「準備基本組合」，下載 FireRedVAD、Haas JA F16 與預設翻譯模型 Index NativeLong 9B · Q5_K_M。
2. 新增專案，匯入音檔或作品目錄。選一條音軌點「處理音軌」，或用「批量處理」勾選多條音軌，一次轉錄與翻譯。
3. 處理完成後，點「匯出字幕」，選擇格式、語言與儲存位置。需要核對時，可在逐字稿搜尋日文或中文，點時間戳回聽原音。

點左上角的版本號開啟「關於 Ownsei」，可檢查新版並下載對應平台的更新包。下載時可關閉視窗繼續使用，稍後再按「安裝並重新啟動」。更新沿用目前的安裝目錄、工作區與模型庫。私人儲存庫可在啟動前設定具備該庫 Contents 讀取權限的 `GH_TOKEN`。

## 架構

Haas JA 先將日語音訊轉成帶時間戳的逐字稿，再由 Index-Nailong 9B 參照前後台詞、術語表和風格指引翻譯成中文字幕。

<p align="center">
  <a href="docs/architecture.svg"><img src="docs/architecture.svg" alt="Ownsei 架構：語音區段偵測、日文轉錄、上下文翻譯與字幕匯出" width="900"></a>
</p>

## 特色

- **中日雙語字幕**　每句日文與對應的中文譯文共用時間軸，可直接匯出雙語字幕，也可單獨輸出日文或中文。
- **一套 Vulkan 後端支援三家顯卡**　NVIDIA、AMD 與 Intel 顯卡都使用 Vulkan 發布包。有支援 Vulkan 的顯示驅動即可執行 GPU 推理，無須配對 CUDA 版本、安裝 ROCm 或 PyTorch。
- **全局與專案術語表**　常用詞的譯法可跨作品沿用，角色名、暱稱或作品專有名詞則放在專案內。術語可逐項啟用或停用。
- **Haas JA 原生輸出時間戳**　這個 616M 參數的日語辨識模型在轉錄時一併輸出時間資訊。Ownsei 可直接建立能逐句回聽的日文字幕，省去額外的對齊模型。

## 方法

### 語音切分與轉錄

1. **音訊前處理**　FFmpeg 將輸入音軌轉為 16 kHz、單聲道、16-bit PCM，供語音偵測與轉錄共用。同一音軌有 WAV 與 MP3 兩種版本時，目錄匯入優先選用 WAV。
2. **語音切分**　預設用 FireRedVAD 與 ncnn 在 CPU 上偵測語音區段。判定門檻、分句靜音長度與區段前後保留時間均可調整，也可改用 Silero VAD 或固定時間窗。
3. **日文轉錄**　speech.cpp 透過 Vulkan 執行 Haas JA，將各區段的辨識結果與時間戳換算到原音軌的時間軸。模型預設為 F16，也提供較省顯存的 Q8_0。

### 上下文翻譯

翻譯時，Ownsei 會提供待譯句前後的日文台詞，並套用你設定的風格指引與術語表。日文逐字稿獨立保存，方便你用同一條音軌切換模型、重譯或比較譯文。

- **文字翻譯選項**　使用 NativeLong 9B（預設 Q5_K_M，另可選 Q4_K_M）時，每批最多翻譯 64 句。容量足夠時，模型可參照整條音軌的日文。超出預算時，先移除較早的翻譯紀錄，再取待譯句前後的連續日文。上下文上限預設為 64K tokens，可在 8K 到 256K 間分級選擇。
- **跨批一致性**　NativeLong 預設參照先前已完成的日中對照。使用 Index-Translate 系列時，預設由 Qwen3.5 4B 整理人物譯名，並優先採用你指定的術語。

### 模型介紹

- **Index-Nailong 9B（預設）**　在介面顯示為「Index NativeLong 9B · Q5_K_M」。模型讀取 Haas JA 產生的日文逐字稿，翻譯時可參照前後台詞與前批譯文。
- **Index Translate ASMR 9B**　將日文逐字稿翻成繁體中文字幕。這款文字模型以 Index-Translate 9B 為基礎，使用日語音聲台詞與人工翻譯的字幕微調，著重角色口吻、成人向用詞與字幕標點。[Hugging Face 模型卡](https://huggingface.co/yzk9/index-translate-asmr-9B)
- **Ownsei-ASMR-S2TT**　專為日語 ASMR 與音聲作品訓練。Haas-ja 讀取當句音訊，Q-Former 將語音特徵傳給 Nailong 9B，讓翻譯同時參照角色的語氣和日文逐字稿，產生繁體或簡體中文字幕。**當待翻譯片段切的比較零碎時此模型會經常輸出重複意思的語句，翻譯品質也未有顯著提升，算是我個人實驗模型，除了好奇以外沒有必要使用。**[Hugging Face 模型卡](https://huggingface.co/yzk9/Ownsei-ASMR-S2TT-ja-zh-v1)

### 字幕輸出

每句譯文沿用對應日文的時間戳，可搜尋、回聽與校訂。匯出可選日文、中文或雙語，支援 VTT、SRT、LRC、ASS 與 JSONL。字幕預設沿用音檔名稱，例如 `01 プロローグ.wav` 對應 `01 プロローグ.vtt`，可存至音檔目錄或其下的 `sub/`。

## 介面截圖

<p align="center">
  <a href="docs/screenshots/batch-progress.webp"><img src="docs/screenshots/batch-progress.webp" alt="批量處理主介面" width="900"></a>
</p>

<p align="center">
  <a href="docs/screenshots/bilingual-player.webp"><img src="docs/screenshots/bilingual-player.webp" alt="雙語播放器" width="900"></a>
</p>

<p align="center">
  <a href="docs/screenshots/backend-console.webp"><img src="docs/screenshots/backend-console.webp" alt="Ownsei 後端啟動視窗，顯示工作區與本機服務網址" width="900"></a>
</p>

## 設定檔與模型存放位置

| 用途 | Linux 預設 | Windows 預設 |
| --- | --- | --- |
| 設定檔 | `~/.config/ownsei/` | `%APPDATA%\ownsei\` |
| 模型 | `~/.local/share/ownsei/models/` | `%LOCALAPPDATA%\ownsei\models\` |
| 下載快取 | `~/.cache/ownsei/` | `%LOCALAPPDATA%\ownsei\cache\` |

Linux 支援 `XDG_CONFIG_HOME`、`XDG_DATA_HOME` 與 `XDG_CACHE_HOME`。模型庫可在「模型管理與環境檢查」選擇或搬移，實際路徑以介面顯示為準。

設定目錄中的 `interface.json` 儲存介面偏好，`global-preferences.json` 儲存全局術語。`storage.json` 記錄自訂模型庫位置，Linux 位於設定目錄，Windows 位於 `%LOCALAPPDATA%\ownsei\`。專案、專案術語與字幕存於安裝目錄的 `workspace/`。

解除安裝時，Linux 執行 `bash uninstall.sh`，Windows 執行 `Uninstall.cmd`，依提示移除程式、共用設定與模型。工作區與音檔會保留。

## 開發

Python 3.12、FastAPI、React 與 TypeScript。Linux 從原始碼啟動另需 Node.js 與 npm。

```sh
bash ownsei.sh         # 安裝依賴並啟動
bash scripts/check.sh  # 執行檢查、測試與前端建置
```

## License

Ownsei 採用 [MIT](LICENSE)。隨附的 [llama.cpp](third_party/llama.cpp-LICENSE) 與 [speech.cpp](third_party/speech.cpp-LICENSE) 也採用 MIT。其他元件與模型授權見[第三方聲明](THIRD_PARTY_NOTICES.md)。
