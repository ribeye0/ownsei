"""Localize launcher messages before the browser is available."""

from __future__ import annotations

import json
import locale
import os

from onsei.user_paths import config_dir


def console_language():
    try:
        value = json.loads((config_dir() / "interface.json").read_text(encoding="utf-8"))
        preference = value.get("locale") if isinstance(value, dict) else None
    except (OSError, ValueError):
        preference = None
    if preference in ("en", "zh-Hant", "zh-Hans"):
        return preference
    tag = (os.getenv("LC_ALL") or os.getenv("LC_MESSAGES") or locale.getlocale()[0] or "").lower()
    if not tag.startswith(("zh", "chinese")):
        return "en"
    return (
        "zh-Hant"
        if any(x in tag for x in ("hant", "traditional", "tw", "hk", "mo", "taiwan", "hong kong"))
        else "zh-Hans"
    )


def console_text(traditional: str, english: str, *, language: str | None = None) -> str:
    language = language or console_language()
    if language == "zh-Hans":
        try:
            from opencc import OpenCC
        except ImportError:  # The offline uninstaller also runs with system Python.
            return traditional

        return OpenCC("t2s").convert(traditional)
    return english if language == "en" else traditional
