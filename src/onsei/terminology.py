"""Editable terminology with explicit disabled overrides and legacy JSON support."""


def term_field(language):
    return "en" if language == "en" else "zh"


def normalize_entries(value, field="zh"):
    if isinstance(value, dict):
        value = [{"ja": ja, field: zh, "enabled": True} for ja, zh in value.items()]
    if not isinstance(value, list):
        raise ValueError("術語表須為 JSON 陣列或對照物件")
    entries, seen = [], set()
    for row in value:
        if not isinstance(row, dict) or set(row) - {"ja", field, "enabled"}:
            raise ValueError(f"Expected glossary fields: ja, {field}, enabled")
        ja, zh, enabled = row.get("ja"), row.get(field), row.get("enabled", True)
        if not isinstance(ja, str) or not isinstance(zh, str) or not ja.strip() or not zh.strip():
            raise ValueError("術語的原文與譯文不可空白")
        if not isinstance(enabled, bool):
            raise ValueError("術語 enabled 須為 true 或 false")
        ja, zh = ja.strip(), zh.strip()
        if ja in seen:
            raise ValueError("術語日文重複：" + ja)
        seen.add(ja)
        entries.append({"ja": ja, field: zh, "enabled": enabled})
    return entries


def project_entries(settings, target=None):
    field = term_field(target or settings.get("target_language"))
    if field == "en":
        return normalize_entries(settings.get("glossary_entries_en", []), field)
    return normalize_entries(settings.get("glossary_entries", settings.get("glossary", {})))


def project_terms(settings):
    field = term_field(settings.get("target_language"))
    return {e["ja"]: e[field] if e["enabled"] else None for e in project_entries(settings)}


def enabled_terms(entries, field="zh"):
    return {e["ja"]: e[field] for e in normalize_entries(entries, field) if e["enabled"]}
