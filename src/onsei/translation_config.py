"""Pinned generation profiles and per-task context options."""

from onsei.context import DOCUMENT_CONFIG, translation_options
from onsei.translation_contract import BATCH_SIZE, CONTEXT_CUES, MAX_SOURCE_CHARS

from onsei.catalog import S2TT_MODEL

SPEECH_PROMPT_VERSION = 4
PROMPT_VERSION = 1
CONFIG = {
    "context": 8192,
    "output_tokens": 6144,
    "batch_size": BATCH_SIZE,
    "context_cues": CONTEXT_CUES,
    "max_batch_source_chars": MAX_SOURCE_CHARS,
    "temperature": 0,
    "repeat_penalty": 1.0,
    "enable_thinking": False,
    "protocol": "ordered-grounded-json",
    "profile_version": 1,
}


def model_prompt_version(model):
    return SPEECH_PROMPT_VERSION if model == S2TT_MODEL else PROMPT_VERSION


def model_config(model, settings=None):
    if model == S2TT_MODEL:
        from onsei.backend import current
        from onsei.s2tt_bundle import speech_device

        device = current()["llm_device"]
        if device == "auto":
            device = speech_device(device)
        return {
            "protocol": "single-cue-speech",
            "precision": "Q5_K_M",
            "audio_queries": 80,
            "context_mode": "audio-only" if settings and settings.get("audio_only") else "track-or-contiguous-window",
            "translation_options": translation_options(settings, model),
            "max_new_tokens": 80,
            "backend": device if device.startswith("Vulkan") else "CUDA",
        }
    if model == "qwen3.5-4b-names":
        return {**CONFIG, "context": 32768}
    options = translation_options(settings, model)
    return {**CONFIG, **DOCUMENT_CONFIG, "context": options["context"], "translation_options": options}
