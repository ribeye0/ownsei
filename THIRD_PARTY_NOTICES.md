# 第三方來源

程式碼使用 MIT。模型權重使用各自的上游授權，固定版本與校驗值見 `src/onsei/catalog.py`。

| 選項 | 模型來源 | 模型卡標示 |
|---|---|---|
| `qwen3.5-4b-names` | [unsloth/Qwen3.5-4B-GGUF](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/tree/e87f176479d0855a907a41277aca2f8ee7a09523) | apache-2.0 |
| `haas-ja-v1.0` / `haas-ja-v1.0-f16` | [sakasegawa/Haas-ja-v1.0-GGUF](https://huggingface.co/sakasegawa/Haas-ja-v1.0-GGUF/tree/6b965d5007ba780585de51549d57a8c1c0d67c7e) · [上游 Haas](https://huggingface.co/third-intelligence/Haas-ja-v1.0) | 見模型卡與上游 Apache-2.0 |
| `index-translate-9b` | [IndexTeam/Index-Translate-9B-GGUF](https://huggingface.co/IndexTeam/Index-Translate-9B-GGUF/tree/d01404384ba429b93f5f63d43573812d103b5bcd) | apache-2.0 |
| `index-nativelong-9b` | [IndexTeam/Index-Nailong-9B-GGUF v1.1](https://huggingface.co/IndexTeam/Index-Nailong-9B-GGUF/tree/6a495efa273b70f41ac94ce649b1bdb2465dc520) | apache-2.0 |

S2TT 共用模式從 Nailong Q5_K_M 還原詞表，程式隨附同版分詞設定與特殊 token 定義。來源見 [Ownsei-ASMR-S2TT v1](https://huggingface.co/yzk9/Ownsei-ASMR-S2TT-ja-zh-v1/tree/e2c2b98f7eaf14e47e7f3a73b6f85d5ee391ffbd/model)，授權見 [Apache-2.0](third_party/Nailong-tokenizer-LICENSE)。

Index Translate ASMR 9B 的完整 GGUF 基於 Index Translate 9B revision `4e06279e62352dab96bbeb6fa0579bca5e822d75`；模型發布包附有 Apache-2.0 與來源 NOTICE。

Haas 透過 [speech.cpp](https://github.com/nyosegawa/speech.cpp/tree/v0.11.2) 執行 GGUF。引擎發布版本與檔案校驗值見 `scripts/release_assets.py`，權重不隨原始碼分發。FireRedVAD 使用官方離線 ncnn 模型與[上游文件連結的轉換檔](https://github.com/lhwcv/FireRedVAD-NCNN-streaming/tree/8e9d2694e7e55abeda4bfdb14f31e56dc0d4c95e/convert/out)。發布包包含 [ncnn](https://github.com/Tencent/ncnn) 與 [kaldi-native-fbank](https://github.com/csukuangfj/kaldi-native-fbank) 的原生模組及其授權。另一個選項為 [Silero VAD GGUF](https://huggingface.co/sakasegawa/silero-vad-GGUF)，來源與固定版本見模型登錄表。

Catppuccin 配色來源採 MIT 授權，Copyright © 2021 Catppuccin；完整文字見 [Catppuccin-LICENSE](third_party/Catppuccin-LICENSE)，[上游授權](https://github.com/catppuccin/catppuccin/blob/main/LICENSE)。

主要 runtime： [llama.cpp](https://github.com/ggml-org/llama.cpp)、[OpenCC](https://github.com/BYVoid/OpenCC)、[FFmpeg](https://ffmpeg.org/legal.html)。它們分別由各自授權管理；Python、前端及模型 runtime 的完整依賴清單見 `uv.lock`、`frontend/package-lock.json`、`scripts/release_assets.py`。

發布包附有 speech.cpp 與 llama.cpp 的 MIT 授權。CUDA 包另含 libcudart、cuBLAS 與 cuBLASLt 執行庫，適用 NVIDIA CUDA 授權（`third_party/NVIDIA-CUDA-EULA.html`），不適用 Ownsei 的 MIT 授權。上游二進位內附的 LLVM OpenMP 等授權一併保留。Windows FFmpeg 依賴由安裝腳本直接從上游下載，使用其 LGPL 授權。
