"""Verify the compact A-arm package before either runtime consumes its tensors."""

import json
import sys
import sysconfig
from importlib.util import find_spec
from onsei.catalog import NAILONG_Q5_FILE as GGUF_FILENAME, NAILONG_Q5_HASH as GGUF_REVISION, S2TT_REVISION
from onsei.util import ROOT, STATE, file_hash

WEIGHTS = "model.safetensors"
BUNDLE_FILES = (
    "bundle.json",
    WEIGHTS,
    GGUF_FILENAME,
    "tokenizer_config.json",
    "tokenizer.json",
    "chat_template.jinja",
    "LICENSE",
    "NOTICE",
)
LIBRARY = ROOT / ".tools/llama/llama-b11541"


# Old A is already embedded in WEIGHTS. Each external file contains only bridge.* tensors.
QFORMER_HASHES = {
    "hant-600": "665b9f20e21efc0bf9c46d7bda64f6d5eeae565c66ad3e7a7d2e55b123313942",
    "hant-v2-350": "9c9cc3d7721507447d4245cd31704737dd647494617bc69fc1a1fc4be7b64e6c",
    "hans-v2-579": "e35b862bea38e794b9e3a733733ad3f781c2dd37042ba9869ba66486dac557e0",
    "hans-300": "b9ff4f98ce8f4681d4dd56c0a76f9e1bdc747fc854a1fbd850bebe8aa2d66632",
}
QFORMER_FILES = {f"qformer-{key}.safetensors": value for key, value in QFORMER_HASHES.items()}
QFORMER_LABELS = {
    "hant-a": "繁體中文 · 舊 A",
    "hant-600": "繁體中文 · 舊版",
    "hans-300": "簡體中文 · 舊版",
    "hant-v2-350": "繁體中文 · v2",
    "hans-v2-579": "簡體中文 · v2",
}


def audio_only_available():
    return (ROOT / ".git").exists() and not (ROOT / "release.json").is_file()


def require_audio_only():
    if not audio_only_available():
        raise ValueError("免轉錄語音直譯僅在開發版提供")


def qformer_weights(directory, choice, *, verify=True):
    if choice == "hant-a":
        if not (directory / WEIGHTS).is_file():
            from onsei.s2tt_shared import HAAS_FILE
            if (directory / HAAS_FILE).is_file():
                raise ValueError("舊 A 僅隨完整模型包提供")
        return directory / WEIGHTS
    if choice not in QFORMER_HASHES:
        raise ValueError("不支援的 Q-Former")
    path = directory / f"qformer-{choice}.safetensors"
    if not path.is_file():
        raise ValueError(f"缺少 {QFORMER_LABELS[choice]}，請在模型管理下載繁簡模型包，或匯入含此 Q-Former 的舊版 ZIP")
    if verify and file_hash(path) != QFORMER_HASHES[choice]:
        raise ValueError(f"Q-Former 校驗失敗：{QFORMER_LABELS[choice]}")
    return path


def cuda_ready():
    return (
        sys.platform.startswith("linux")
        and all((STATE / runtime / "bin/python").is_file() for runtime in ("haas", "training"))
        and (LIBRARY / "libllama.so").is_file()
        and any((STATE / "s2tt-native").glob("_ownsei_llama*.so"))
    )


def packaged_extension():
    from onsei.backend import binary
    try:
        library = binary("llama").parent
    except ValueError:
        return None
    module = library / ("_ownsei_vulkan" + sysconfig.get_config_var("EXT_SUFFIX"))
    driver = library / ("ggml-vulkan.dll" if sys.platform == "win32" else "libggml-vulkan.so")
    return module if module.is_file() and driver.is_file() else None


def vulkan_ready():
    if packaged_extension():
        return all(find_spec(name) for name in ("ml_dtypes", "jinja2", "safetensors", "tokenizers"))
    from onsei.backend import binary
    try:
        library = binary("llama").parent
    except ValueError:
        return False
    return (sys.platform.startswith("linux") and (library / "libggml-vulkan.so").is_file()
            and (STATE / "s2tt-vulkan/bin/python").is_file()
            and any((STATE / "s2tt-native").glob("_ownsei_vulkan*.so")))


def runtime_ready():
    return vulkan_ready() or cuda_ready()


def speech_devices():
    from onsei.backend import devices

    rows = [r for r in devices("llama") if r["id"].startswith("Vulkan")] if vulkan_ready() else []
    if cuda_ready():
        rows.append({"id": "CUDA0", "name": "NVIDIA CUDA · PyTorch"})
    return rows


def speech_device(requested):
    rows = speech_devices()
    if requested == "auto" and rows:
        return rows[0]["id"]
    if any(r["id"] == requested for r in rows):
        return requested
    raise ValueError(f"S2TT 裝置 {requested} 無法使用，請先安裝 Vulkan 語音翻譯執行環境或選擇可用裝置")


def read_acoustic_bundle(path):
    if file_hash(path / "bundle.json") != S2TT_REVISION:
        raise ValueError("Q5 精簡包版本不符")
    manifest = json.loads((path / "bundle.json").read_text(encoding="utf-8"))
    checks = manifest["sha256"].copy()
    if not (path / WEIGHTS).is_file():
        from onsei.s2tt_shared import HAAS_FILE, HAAS_HASH
        del checks[WEIGHTS]
        checks[HAAS_FILE] = HAAS_HASH
    for name, checksum in checks.items():
        if name != GGUF_FILENAME and file_hash(path / name) != checksum:
            raise ValueError(f"Q5 精簡包校驗失敗：{name}")
    return manifest


def verify_gguf(path):
    if file_hash(path / GGUF_FILENAME) != GGUF_REVISION:
        raise ValueError(f"Bundle file mismatch: {GGUF_FILENAME}")


def component(path, prefix):
    from safetensors import safe_open

    with safe_open(path, framework="pt", device="cpu") as archive:
        return {k.removeprefix(prefix): archive.get_tensor(k) for k in archive.keys() if k.startswith(prefix)}


def load_haas_modules(path):
    from nemo.collections.asr.modules import AudioToMelSpectrogramPreprocessor, ConformerEncoder
    from onsei.s2tt import DTYPE

    manifest = json.loads((path / "bundle.json").read_text(encoding="utf-8"))
    config = manifest["haas"]
    shared = None
    if not (path / WEIGHTS).is_file():
        from onsei.s2tt_shared import HaasEncoder, HAAS_FILE
        import torch
        shared = HaasEncoder(path / HAAS_FILE)
    modules = []
    for name, cls in (("preprocessor", AudioToMelSpectrogramPreprocessor), ("encoder", ConformerEncoder)):
        if name == "encoder":
            from transformers.modeling_utils import no_init_weights

            # Skip randomizing parameters that the checkpoint replaces. NeMo still builds its position table.
            with no_init_weights():
                module = cls(**config[name])
        else:
            module = cls(**config[name])
        prefix = f"haas.{name}."
        if shared is None:
            weights = component(path / WEIGHTS, prefix)
        else:
            weights = {k.removeprefix(prefix): torch.from_numpy(shared.get_tensor(k).copy())
                       for k in shared.shapes if k.startswith(prefix)}
        module.load_state_dict(weights, assign=True)
        modules.append(module.eval().to(device="cuda", dtype=DTYPE))
    return modules
