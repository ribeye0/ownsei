"""Validate a single generated subtitle and choose a bounded retry when needed."""

import re
from dataclasses import dataclass
from onsei.translation_contract import polluted

MAX_SECONDS = 30
_NUMBERED = re.compile(r"(?m)^\s*(?:[\[【［]\d+[\]】］]|\d+[.)、](?!\d)|第\d+(?:至\d+)?行)")
_LABEL = re.compile(
    r"^(?:[-*#] |(?:繁體中文|繁體中文字幕|台灣繁中|简体中文字幕|简体中文|翻译结果|翻译|译文|翻譯結果|翻譯|譯文|字幕|translation|assistant)"
    r"(?:如下)?\s*[:：])",
    re.I,
)
_LOOP = re.compile(r"(.{4,})\1|(.{2,3})\2{2,}|(.)\3{3,}")
_DUPLICATE_MODIFIER = re.compile(r"(?:就|覺得|變得|會|還|也)([更很最])\1|(到底|究竟)(?:…+|\.{3,})\2")
_DOUBLED_WORD = re.compile(r"([\u3400-\u9fff]{2,3})\1")
_JAPANESE_SCRIPT = re.compile(r"[ぁ-ゖァ-ヺ気錬]")
_JAPANESE_PRONOUN_LIST = re.compile(r"(?:私|僕|俺)(?:[、，,]\s*(?:私|僕|俺))+[。！…]?")
_HANGUL = re.compile(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]")
_CLAUSE_ECHO = re.compile(
    r"(?:^|[，,。！？!?])\s*([\u3400-\u9fff]{3,})[，,]\s*[你我他她](?:會|能|要|想)?\1(?=[。！？!?，,]|$)"
)


def subtitle_flags(text, stop):
    """Check the rendered text, preserving short stutters and legitimate numbers."""
    compact = "".join(c for c in text if c.isalnum())
    flags = []
    if not text.strip():
        flags.append("empty")
    elif not re.search(r"[\u3400-\u9fff]", text):
        flags.append("no_chinese")
    clauses = [c.strip() for c in re.split(r"[。！？!?\n]+", text)]
    clauses = ["".join(c for c in clause if c.isalnum()) for clause in clauses]
    substantial = [c for c in clauses if len(c) >= 2]
    triples = re.finditer(r"([\u3400-\u9fff])\1\1", text)
    word_loop = any(m[1] not in "哈呵嘿嗯啊嗚喔噗咚啪嘻唔哇欸" for m in triples)
    duplicate_clause = len(set(substantial)) != len(substantial)
    if (
        word_loop
        or duplicate_clause
        or has_word_loop(text)
        or _LOOP.search(compact)
        or _CLAUSE_ECHO.search(text)
    ):
        flags.append("repeated")
    if len(text.strip().splitlines()) > 1:
        flags.append("multi_line")
    if _NUMBERED.search(text) or re.search(r"[\[［]\d+[\]］]", text):
        flags.append("numbered")
    if polluted(text) or "```" in text or _LABEL.match(text) or "待譯句" in text or "待译句" in text:
        flags.append("markup")
    if re.search(r"[\x00-\x08\x0e-\x1b\x7f\ufffd]", text):
        flags.append("invalid_character")
    if _JAPANESE_SCRIPT.search(text) or _JAPANESE_PRONOUN_LIST.fullmatch(text):
        flags.append("residual_japanese")
    if _HANGUL.search(text):
        flags.append("residual_korean")
    if "真係" in text and "嘅" in text:
        flags.append("cantonese_register")
    if stop == "limit":
        flags.append("hit_cap")
    elif stop != "eos":
        flags.append("incomplete")
    return flags


def has_word_loop(text):
    return bool(_DOUBLED_WORD.search(text) or _DUPLICATE_MODIFIER.search(text))


# Restrict recovery to Japanese speech that itself repeats a syllable or phrase.
_SOURCE_REPEAT = re.compile(
    r"([ぁ-ヺ一-龯々ー]{2,16}?)[、，,。… .]*\1|([ぁ-ヺ一-龯ー])(?:[、，,。… .]*\2){2}"
)
_HAN_RUN = re.compile(r"([\u3400-\u9fff])(?:[、，, …]*\1){2,}")
_HAN_PHRASE_RUN = re.compile(r"([\u3400-\u9fff]{2,16}?)(?:[、，, …]*\1)+")


def condense_repetition(text):
    # Keep two beats for a repeated syllable, one for a repeated phrase.
    text = _HAN_RUN.sub(r"\1\1", text)
    return _HAN_PHRASE_RUN.sub(r"\1", text)


def choose_subtitle(candidates, *, diagnostics=False, terms=None, converter, repeated_source=""):
    """Evaluate lazy candidates in order. Only a complete, validated cue can be delivered."""
    flags = {}
    attempts = {}
    result = {"subtitle": None, "subtitle_source": None, "needs_format_review": True}
    required = {ja: converter.convert(zh) for ja, zh in (terms or {}).items()}
    missing = dict(required)
    condensed = []

    def attempts_in_order():
        yield from candidates
        if result["subtitle"] is None:
            yield from condensed

    for source, sample in attempts_in_order():
        rendered = converter.convert(sample["prediction"].strip())
        flags[source] = subtitle_flags(rendered, sample["stop"])
        if diagnostics:
            attempts[source] = sample
        if flags[source]:
            if flags[source] == ["repeated"] and _SOURCE_REPEAT.search(repeated_source):
                compact = condense_repetition(rendered)
                # A runaway loop can coincidentally accompany a short stutter.
                # Never rescue it by discarding an unbounded amount of text.
                removed = len(rendered) - len(compact)
                preserves_terms = all(zh not in rendered or zh in compact for zh in required.values())
                if 0 < removed <= 4 * len(repeated_source) and preserves_terms and not subtitle_flags(compact, "eos"):
                    condensed.append((f"{source}_condensed", {"prediction": compact, "stop": "eos"}))
            continue
        omitted = {ja: zh for ja, zh in required.items() if zh not in rendered}
        if result["subtitle"] is None or len(omitted) < len(missing):
            result.update(subtitle=rendered, subtitle_source=source, needs_format_review=False)
            missing = omitted
        if not omitted:
            break
    result["format_flags"] = flags
    if required:
        result.update(
            effective_glossary=required, missing_glossary=missing, needs_glossary_review=bool(missing)
        )
    if diagnostics:
        result["attempts"] = attempts
    return result


@dataclass(frozen=True)
class Scene:
    lines: tuple[str, ...]
    first: int
    last: int
    target: str

    def __post_init__(self):
        if not 0 <= self.first <= self.last < len(self.lines) or not self.target.strip():
            raise ValueError("invalid target line range or empty Japanese target")


# Trailing topic fragments and short replies are often fused into one ASR cue.
# Keep uncertain pauses intact (a speaker can hesitate in the middle of a sentence).
_TURN_EDGE = re.compile(
    r"(?:…+|[。！？!?])(?=(?:うん[、…]|ええ[、…]|あれ[、]|おや[、]|え[?？]$|ん[?？]$|いいですか[、]|あー[、].{1,12}先輩|"
    r"(?:私|わたし|僕|俺|[ァ-ヺー]{2,}(?:ちゃん|くん|さん|先輩))(?:は|が)[、…]*$))"
    r"|(?<=ください)(?=もっと)|(?<=ですから)(?=えへへ|うん[、])"
    r"|(?<=よ)(?=それは[、…]*$)|(?<=だからね)(?=なっ…)"
)
_SUBJECT_CUE = re.compile(
    r"には.{0,12}(?:ない|ません)|(?:までは|みたい|そうなのに|てほしい|て欲しい|させた|"
    r"そういうことですか|ようにも見え|っていうのは)"
)


def dialogue_parts(text):
    start = 0
    parts = []
    for match in _TURN_EDGE.finditer(text):
        piece = text[start : match.end()]
        if any(c.isalnum() for c in piece):
            parts.append(piece)
            start = match.end()
    if not parts or not text[start:]:
        return None
    return (*parts, text[start:])


def subject_reading(scene):
    target = scene.target
    if re.search(r"には.{0,6}(?:伝え|教え|話し)", target):
        return "『相手には伝える／教える』的相手是收訊人。分開傳話的人與收訊人，沒有自稱就避免補『我』。"
    if "までは" in target and any("みたい" in line for line in scene.lines[scene.last + 1 : scene.last + 2]):
        return "前後在回顧同一人的往事，下句『みたい』是旁觀者的推測。中文可省主語；『までは』包含該段時期。"
    if re.search(r"(私|僕|俺)には.+見え", target):
        return "『私には…ように見える』的『我』是觀察者。用『在我看來』承接，另外判斷被觀察者的行動。"
    if "てほしい" in target or "て欲しい" in target:
        return "『てほしい』是希望他人去做；區分許願者與實際要做的人。"
    return ""


def dialogue_hint(scene, nearby_terms, parts, *, segment=False):
    if not parts and not _SUBJECT_CUE.search(scene.target):
        return ""
    before = scene.lines[max(0, scene.first - 3) : scene.first]
    after = scene.lines[scene.last + 1 : scene.last + 3]
    # Line ends nearest to the target survive unusually long transcripts.
    hint = "相鄰原文（只用來判斷誰在說誰，勿譯入本句）：\n"
    if before:
        hint += "前：" + " ｜ ".join(line[-140:] for line in before) + "\n"
    if after:
        hint += "後：" + " ｜ ".join(line[:140] for line in after) + "\n"
    if nearby_terms:
        hint += (
            "鄰句用詞僅供辨認，勿自行加入："
            + "、".join(f"{ja}＝{zh}" for ja, zh in nearby_terms.items())
            + "\n"
        )
    if parts and re.match(r"^[はがをに]", parts[0]) and before:
        hint += f"前句末尾「{before[-1][-20:]}」接上「{parts[0]}」才成句；只翻當前語段的部分。\n"
    if parts and not segment:
        clauses = "、".join(f"「{part}」" for part in parts)
        hint += (
            f"本句語段依次是{clauses}。逐段保留，不把後段的我或稱呼當成前段主語。"
            "各段譯在同一行，中間用 —— 隔開。簡短回應、未說完的半句也須保留。\n"
        )
    elif not segment:
        hint += "先分清說話者、聽者及正在談的人。省略的主語沿用話題，無從確定時中文也省略。\n"
    reading = subject_reading(scene)
    return hint + (reading + "\n" if reading else "")


def attribution_risk(scene, prediction, terms, nearby_terms):
    """Identify a narrow, checkable ambiguity; these are review hints, not speaker labels."""
    target = scene.target
    if not re.search(r"私|わたし|あたし|僕|俺|あなた|君は", target):
        if re.search(r"には.{0,6}(?:伝え|教え|話し)", target) and re.search(r"[我你妳]", prediction):
            return "原文沒有明示我或你。保留收訊者，依前後文或用無人稱句交代傳話，不把話題人物翻成當面稱呼。"
        if "までは" in target and subject_reading(scene) and re.search(r"[我你妳]", prediction):
            return "用省略人稱的中文保留此處的話題，時間範圍包含『まで』前指的時期。"
        if re.search(r"て[ほ欲]しい", target) and re.search(r"我也?想(?:和|跟|與|与)", prediction):
            return "許願者希望另一個人採取行動。可用『希望能……』，別譯成許願者本人想做。"
    # A bound title in a glossary entry applies to its own name, not every
    # occurrence of the bare title in this or the next line.
    bare_ja, bare_zh = target, prediction
    for ja, zh in sorted(terms.items(), key=lambda item: -len(item[0])):
        bare_ja = bare_ja.replace(ja, "")
        bare_zh = bare_zh.replace(zh, "")
    if "先輩" in bare_ja:
        for zh in (*terms.values(), *nearby_terms.values()):
            for title in ("學姊", "學姐", "學長", "学姐", "学长"):
                if zh.endswith(title) and re.search(
                    "學[姊姐]" if title in ("學姊", "學姐") else title, bare_zh
                ):
                    return "具名人物的譯名只用於完整稱呼。其餘單獨的先輩若身分不明，用中性的前輩，不套用該人性別。"
    return ""
