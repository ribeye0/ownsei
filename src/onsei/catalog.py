"""Pinned model catalog. Static metadata only; no downloads or runtime imports."""

def vad_libraries(platform):
    suffix = "cp312-win_amd64.pyd" if platform == "windows" else "cpython-312-x86_64-linux-gnu.so"
    return ("ncnn/ncnn." + suffix, "_kaldi_native_fbank." + suffix)


FIRERED_BYTES = 1_187_804  # Offline graph, weights and two CMVN vectors

NAILONG_Q5 = "index-nativelong-9b-q5-k-m"
NAILONG_Q5_FILE = "Index-Nailong-9B.Q5_K_M.gguf"
NAILONG_Q5_HASH = "5881cbe8c521e8434861cdb540a65e80115b637788ad86d9c343c896b75c59ee"
SHARED_Q5_FILES = (NAILONG_Q5_FILE, "bundle.json", "LICENSE", "NOTICE")

S2TT_MODEL = "ownsei-s2tt-nailong-9b-a-q5-k-m"
S2TT_REVISION = "7fde527ba811d85f9130d812a4a6bebca82b8dbdc214548777f47424765a9a1b"

S2TT_HUB_REVISION = "e2c2b98f7eaf14e47e7f3a73b6f85d5ee391ffbd"
S2TT_DEFAULT_QFORMER = {"zh-Hant": "hant-v2-350", "zh-Hans": "hans-v2-579"}
# Unpacked model/ files in the pinned release. The runtime ships with Ownsei.
S2TT_HUB_SIZES = {
    NAILONG_Q5_FILE: 6_467_969_600,
    "LICENSE": 11_343,
    "NOTICE": 305,
    "bundle.json": 2_196,
    "chat_template.jinja": 7_756,
    "model.safetensors": 1_245_466_952,
    "qformer-hans-v2-579.safetensors": 27_457_480,
    "qformer-hant-v2-350.safetensors": 27_457_480,
    "tokenizer.json": 19_989_325,
    "tokenizer_config.json": 1_126,
}

S2TT_REPO = "yzk9/Ownsei-ASMR-S2TT-ja-zh-v1"
REGISTRY = {
    NAILONG_Q5: (S2TT_REPO, S2TT_HUB_REVISION, None),
    S2TT_MODEL: (S2TT_REPO, S2TT_HUB_REVISION, "s2tt"),
    "firered-vad": ("lhwcv/FireRedVAD-NCNN-streaming", "8e9d2694e7e55abeda4bfdb14f31e56dc0d4c95e", "vad"),
    "haas-ja-v1.0": ("sakasegawa/Haas-ja-v1.0-GGUF", "6b965d5007ba780585de51549d57a8c1c0d67c7e", "speech"),
    "haas-ja-v1.0-f16": (
        "sakasegawa/Haas-ja-v1.0-GGUF",
        "6b965d5007ba780585de51549d57a8c1c0d67c7e",
        "speech",
    ),
    "index-translate-9b": (
        "IndexTeam/Index-Translate-9B-GGUF",
        "d01404384ba429b93f5f63d43573812d103b5bcd",
        None,
    ),
    "index-nativelong-9b": (
        "IndexTeam/Index-Nailong-9B-GGUF",
        "6a495efa273b70f41ac94ce649b1bdb2465dc520",
        None,
    ),
    "index-translate-ownsei-sft48-q4-k-m": (
        "yzk9/index-translate-asmr-9B",
        "260747b5571a480f9418b7f3d641ee6af75f34c8",
        None,
    ),
}
SPEECH_FILES = {
    "haas-ja-v1.0": (
        "Haas-616M-ja-v1.0-Q8_0.gguf",
        "cd5f60b2f1c411404b83fca4a65e3ce30a26d9e951b6a346529e65f22758afeb",
    ),
    "haas-ja-v1.0-f16": (
        "Haas-616M-ja-v1.0-F16.gguf",
        "f752e02f68c1dfff795900e40aa82e5302976fb5360080fcbd330d8b3c992cd8",
    ),
}
ASR_MODELS = frozenset(("haas-ja-v1.0", "haas-ja-v1.0-f16"))

GGUF = {
    NAILONG_Q5: NAILONG_Q5_FILE,
    "index-translate-9b": "Index-Translate-9B.Q4_K_M.gguf",
    "index-nativelong-9b": "Index-Nailong-9B.Q4_K_M.gguf",
    "index-translate-ownsei-sft48-q4-k-m": "Ownsei-Index-Translate-9B-SFT48.Q4_K_M.gguf",
}
GGUF_SHA256 = {
    NAILONG_Q5: NAILONG_Q5_HASH,
    "index-translate-9b": "9cc6758b0007f4cbf42ea3400768cbff91ae74ef8d640e467158348426d33713",
    "index-nativelong-9b": "8ae7b1b66f52a854a3bfb65fff30ffc6bbda6db071b3c4d98972c2a3e61525f7",
    "index-translate-ownsei-sft48-q4-k-m": "72aeb84450fa702f9d21efa4c427f9cc12e7b9c5a01a6120414444052dd80f97",
}
DEFAULT_ASR = "haas-ja-v1.0-f16"
DEFAULT_TRANSLATION = NAILONG_Q5

MODEL_INFO = {
    NAILONG_Q5: ("Index NativeLong 9B · Q5_K_M", "translation", "9B", "GGUF Q5_K_M · 64K context",
                 sum(S2TT_HUB_SIZES[f] for f in SHARED_Q5_FILES) / 10**9, "顯存需求隨上下文容量增加"),
    S2TT_MODEL: ("Ownsei-ASMR-S2TT · Q5_K_M", "translation", "9B + Haas-ja", "Haas-ja + Q-Former + Nailong 9B · Q5_K_M", sum(S2TT_HUB_SIZES.values()) / 10**9, "約 6–7 GiB"),
    "firered-vad": ("FireRedVAD（Haas 台詞篩選）", "vad", "0.59M", "ncnn CPU", FIRERED_BYTES / 10**9, "CPU；不佔顯存"),
    "haas-ja-v1.0": (
        "Haas JA Q8_0 · speech.cpp",
        "asr",
        "616M",
        "GGUF Q8_0 · Vulkan / CPU · 原生時間戳",
        0.66,
        "約 1–3 GiB",
    ),
    "haas-ja-v1.0-f16": (
        "Haas JA F16 · speech.cpp",
        "asr",
        "616M",
        "GGUF F16 · Vulkan / CPU · 原生時間戳",
        1.23,
        "約 2–4 GiB",
    ),
    "index-translate-9b": ("Index Translate 9B", "translation", "9B", "GGUF Q4_K_M", 5.8, "約 6–9 GiB"),
    "index-nativelong-9b": (
        "Index NativeLong 9B · Q4_K_M",
        "translation",
        "9B",
        "GGUF Q4_K_M · 64K context",
        5.63,
        "64K 已實測；上下文可選 8K–256K，顯存需求隨容量增加",
    ),
    "index-translate-ownsei-sft48-q4-k-m": (
        "Index Translate ASMR 9B",
        "translation",
        "9B",
        "GGUF Q4_K_M · SFT 已合併",
        5.780090304,
        "約 6–9 GiB",
    ),
}

TRANSLATION_MODELS = frozenset(GGUF) | {S2TT_MODEL}


def translation_targets(model):
    if model not in TRANSLATION_MODELS:
        return ()
    if model in (NAILONG_Q5, "index-nativelong-9b", "index-translate-9b"):
        return ("zh-Hant", "zh-Hans", "en")
    return ("zh-Hant", "zh-Hans")


def require_translation_target(model, target):
    if target not in translation_targets(model):
        raise ValueError(f"{model} does not support translation to {target}")
