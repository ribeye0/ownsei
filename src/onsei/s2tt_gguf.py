"""Nailong Q5_K_M with the A bridge, full-document state, and shared subtitle decoding rules."""

from functools import lru_cache
import json
import re
from pathlib import Path
import sys
import numpy as np

from onsei.s2tt_bundle import LIBRARY, GGUF_FILENAME
from onsei.s2tt_data import (
    Scene,
    attribution_risk,
    choose_subtitle,
    dialogue_hint,
    dialogue_parts,
    has_word_loop,
)
from onsei.preferences import converter_for

from onsei.util import STATE


TARGET_INSTRUCTION = (
    "以上對話僅供查閱人物關係與用詞。現在只翻譯下方〈待譯句〉內的日文，"
    "回覆一行台灣繁體中文字幕；省略行號、說明和其他台詞。譯完本句即結束。"
)


class GGUFTranslator:
    language = "zh-Hant"

    def __init__(self, path, manifest, instruction, language, context_limit, device="CUDA0"):
        self.language = language
        self.context_limit = context_limit
        self.instruction = instruction
        self.converter = converter_for({"target_language": language})
        sys.path.insert(0, str(STATE / "s2tt-native"))
        gguf = path / GGUF_FILENAME
        self.width = manifest["text"]["hidden_size"]
        vocab = manifest["text"]["vocab_size"]
        if device.startswith("Vulkan"):
            from onsei.backend import binary
            from onsei.s2tt_vulkan import BundleTokenizer, extension

            self.native = extension().Decoder(
                str(gguf), str(binary("llama").parent), self.width, vocab, device
            )
            self.tok = BundleTokenizer(path)
        else:
            from _ownsei_llama import Decoder
            from transformers import AutoTokenizer

            self.native = Decoder(str(gguf), str(LIBRARY), self.width, vocab)
            self.tok = AutoTokenizer.from_pretrained(path, local_files_only=True)
        self.setup_prompt(manifest["eos_token_id"], manifest["prompt_format"])
        self.cached_document = None

    def setup_prompt(self, eos, prompt_format):
        self.stop = {eos} if isinstance(eos, int) else set(eos)
        self.turn_end = self.tok.convert_tokens_to_ids("<|im_end|>")
        self.stop.add(self.turn_end)
        if prompt_format != 2:
            raise ValueError("Unsupported Q5 speech prompt format")
        messages = [
            {"role": "system", "content": "SCENE_SLOT\n"},
            {"role": "user", "content": "TARGET_SLOT"},
        ]
        template = self.tok.apply_chat_template(
            messages,
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        self.chat_open, remainder = template.split("SCENE_SLOT")
        self.after_scene, chat_close = remainder.split("TARGET_SLOT")
        self.close_ids = self.ids(chat_close)

    def prefix_ids(self, lines):
        numbered = "\n".join(f"[{i}] {line}" for i, line in enumerate(lines, 1))
        return self.ids(self.chat_open + self.instruction + "\n整幕日文：\n" + numbered + self.after_scene)

    def target_prompt(self, scene):
        if self.language == "zh-Hans":
            return (
                "以上对话仅供查阅人物关系与用词。现在只翻译下方〈待译句〉内的日文，"
                "回复一行简体中文字幕；省略行号、说明和其他台词。译完本句即结束。"
                f"\n目标范围：第{scene.first + 1}至{scene.last + 1}行\n"
                f"〈待译句〉{scene.target}〈/待译句〉"
            )
        return (
            f"{TARGET_INSTRUCTION}\n目標範圍：第{scene.first + 1}至{scene.last + 1}行\n"
            f"〈待譯句〉{scene.target}〈/待譯句〉"
        )

    def complete_scores(self, scores, advance, max_new, single_line, veto=None):
        generated = []
        stop = "limit"
        blocked = self.single_line_blocklist() if single_line else None
        for _ in range(max_new):
            if blocked is not None:
                scores[..., blocked] = -np.inf
                if generated:
                    used = list(set(generated))
                    prior = scores[..., used]
                    scores[..., used] = np.where(prior < 0, prior * 1.1, prior / 1.1)
            next_id = int(scores.argmax())
            if blocked is not None and next_id not in self.stop and self._would_repeat(generated, next_id):
                # Rerank only when the best continuation creates a duplicate across token boundaries.
                for alternative in np.argsort(-scores, kind="stable")[:16].tolist():
                    if alternative in self.stop or not self._would_repeat(generated, alternative):
                        next_id = alternative
                        break
                else:
                    stop = "word_loop"
                    break
            if veto is not None and next_id not in self.stop and veto(self.tok.decode([*generated, next_id])):
                for alternative in np.argsort(-scores, kind="stable")[:32].tolist():
                    if alternative in self.stop or not veto(self.tok.decode([*generated, alternative])):
                        next_id = alternative
                        break
                else:
                    stop = "role_conflict"
                    break
            if next_id in self.stop:
                stop = "eos"
                break
            generated.append(next_id)
            scores = advance(next_id)
        return {
            "prediction": self.tok.decode(generated, skip_special_tokens=True).strip(),
            "stop": stop,
            "tokens": len(generated),
        }

    def _would_repeat(self, generated, next_id):
        return has_word_loop(self.tok.decode([*generated, next_id], clean_up_tokenization_spaces=False))

    @lru_cache(maxsize=1)
    def single_line_blocklist(self):
        # Include tokens that combine punctuation with a newline, and keep EOS available.
        blocked = set(self.tok.all_special_ids) - self.stop
        for start in range(0, len(self.tok), 2048):
            ids = range(start, min(start + 2048, len(self.tok)))
            pieces = self.tok.batch_decode([[i] for i in ids], clean_up_tokenization_spaces=False)
            for i, piece in zip(ids, pieces, strict=True):
                if re.search(r"[ぁ-ゖァ-ヺ\r\n\v\f\x1c-\x1e\x85\u2028\u2029]", piece):
                    blocked.add(i)
        return np.asarray(sorted(blocked - self.stop), dtype=np.intp)

    def direct_prompt(self, target, glossary_hint):
        return self.tok.apply_chat_template(
            [
                {"role": "system", "content": self.instruction},
                {"role": "user", "content": glossary_hint + target},
            ],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )

    def first_pass_prompt(self, scene, terms=None, nearby_terms=None, history=()):
        parts = dialogue_parts(scene.target)
        linguistic_hint = dialogue_hint(scene, nearby_terms, parts)
        hint = ""
        if terms:
            hint += (
                "本句請使用以下指定譯名，只輸出完整的一句譯文。\n"
                + json.dumps(terms, ensure_ascii=False)
                + "\n"
            )

        # Reserve mandatory target, audio and output first. Optional local hints
        # must not make a previously fitting single cue exceed the user's limit.
        isolated_target = Scene((scene.target,), 0, 0, scene.target)

        def fits_hint(extra):
            return (
                len(self.document_ids(isolated_target.lines))
                + len(self.ids(extra + hint + self.target_prompt(isolated_target)))
                + len(self.close_ids)
                + 160
                <= self.context_limit
            )

        if linguistic_hint and not fits_hint(linguistic_hint):
            linguistic_hint = ""
        hint = linguistic_hint + hint
        # Keep the full target and audio. Trim older history before narrowing the Japanese window.
        history = list(history)
        while history:
            context = "前文已完成譯文，只供承接：" + json.dumps(history, ensure_ascii=False) + "\n"
            budget = len(self.ids(context + hint + self.target_prompt(scene))) + len(self.close_ids) + 160
            if budget + len(self.document_ids(scene.lines)) <= self.context_limit:
                hint = context + hint
                break
            history = history[1:]
        while len(scene.lines) > 1:
            budget = len(self.ids(hint + self.target_prompt(scene))) + len(self.close_ids) + 160
            if budget + len(self.document_ids(scene.lines)) <= self.context_limit:
                break
            count = (len(scene.lines) + 1) // 2
            start = max(0, min(scene.first - count // 2, len(scene.lines) - count))
            scene = Scene(
                scene.lines[start : start + count], scene.first - start, scene.last - start, scene.target
            )

        return scene, hint, parts, linguistic_hint

    def translate(self, scene, frame, *, diagnostics=False, terms=None, nearby_terms=None, history=()):
        scene, hint, parts, linguistic_hint = self.first_pass_prompt(scene, terms, nearby_terms, history)

        def candidates():
            audio = self.decode(scene, frame, glossary_hint=hint)
            if (
                parts
                and linguistic_hint
                and len(re.findall(r"(?<=\S)\s*—+\s*(?=\S)", audio["prediction"])) < len(parts) - 1
            ):
                # Request the missing half independently only when the audio
                # decoder merged both clauses. Never invent sub-cue timestamps.
                rendered = []
                for part in parts:
                    segment_hint = dialogue_hint(scene, nearby_terms, parts, segment=True)
                    local_terms = {ja: zh for ja, zh in (terms or {}).items() if ja in part}
                    if local_terms:
                        segment_hint += (
                            "本語段指定譯名：" + json.dumps(local_terms, ensure_ascii=False) + "\n"
                        )
                    segment_hint += "只譯下列單一語段，短回應和半句照譯，勿續寫：\n"
                    if len(self.ids(self.direct_prompt(part, segment_hint))) + 80 > self.context_limit:
                        break
                    sample = self.direct_translation(part, segment_hint)
                    if sample["stop"] != "eos" or not sample["prediction"].strip():
                        break
                    rendered.append(sample["prediction"].strip())
                if len(rendered) == len(parts):
                    yield "turn_text", {"prediction": " —— ".join(rendered), "stop": "eos"}
            yield "audio", audio
            yield "text_only", self.decode(scene, None, glossary_hint=hint)
            # Retry with just the complete target. A bad first line can be a truncated translation.
            target = " ".join(scene.target.splitlines())
            isolated = Scene((target,), 0, 0, target)
            yield "target_audio", self.decode(isolated, frame, single_line=True, glossary_hint=hint)
            yield "direct_text", self.direct_translation(target, hint)

        result = choose_subtitle(
            candidates(), diagnostics=diagnostics, terms=terms, converter=self.converter,
            repeated_source=scene.target,
        )
        subtitle = result["subtitle"]
        if subtitle:
            risk = attribution_risk(scene, subtitle, terms or {}, nearby_terms or {})
            if risk:
                repair_hint = (
                    hint
                    + "依日文重譯這句，注意："
                    + risk
                    + "\n"
                    + "可參考但須核對的初稿："
                    + subtitle
                    + "\n只輸出修訂字幕。待譯日文：\n"
                )
                if len(self.ids(self.direct_prompt(scene.target, repair_hint))) + 80 <= self.context_limit:

                    def veto(text):
                        return bool(attribution_risk(scene, text, terms or {}, nearby_terms or {}))

                    candidate = self.direct_translation(scene.target, repair_hint, veto=veto)
                    checked = choose_subtitle(
                        [("role_text", candidate)],
                        terms=terms,
                        converter=self.converter,
                        diagnostics=diagnostics,
                    )
                    revised = checked["subtitle"]
                    if (
                        revised
                        and not checked.get("missing_glossary")
                        and (not parts or len(revised.split("——")) == len(parts))
                        and not attribution_risk(scene, revised, terms or {}, nearby_terms or {})
                    ):
                        checked["format_flags"] = {**result["format_flags"], **checked["format_flags"]}
                        if diagnostics:
                            checked["attempts"] = {**result["attempts"], **checked["attempts"]}
                        result = checked
                    else:
                        result["needs_dialogue_review"] = True
                else:
                    result["needs_dialogue_review"] = True
        if parts and result["subtitle"] and len(re.split(r"—+", result["subtitle"])) != len(parts):
            result["needs_dialogue_review"] = True
        if linguistic_hint:
            result["dialogue_segments"] = list(parts or ())
            result["context_glossary"] = nearby_terms or {}
        return result

    def ids(self, text):
        return np.asarray(self.tok.encode(text, add_special_tokens=False), dtype=np.int32)

    @lru_cache(maxsize=2)
    def document_ids(self, lines):
        return self.prefix_ids(lines)

    def reserve(self, count, *, independent=False):
        if count > self.context_limit:
            raise ValueError("字幕句段與指引超過所選上下文容量")
        if self.native.reserve(count):
            self.cached_document = None
        elif independent and self.cached_document is not None:
            # Independent fallback prompts cannot share the document's KV cells.
            if len(self.document_ids(self.cached_document)) + count > self.native.capacity():
                self.native.clear(1)
                self.native.clear(0)
                self.cached_document = None

    def complete_native(self, pos, max_new, single_line, veto=None):
        def scores():
            return self.native.logits()

        def advance(token):
            nonlocal pos
            self.native.tokens(np.array([token], dtype=np.int32), 1, pos, True)
            pos += 1
            return scores()

        return self.complete_scores(scores(), advance, max_new, single_line, veto)

    def decode(self, scene, frame, max_new=80, *, single_line=False, glossary_hint=""):
        prefix = self.document_ids(scene.lines)
        target = self.ids(glossary_hint + self.target_prompt(scene))
        speech = frame
        pos = len(prefix)
        self.reserve(
            pos + len(target) + (len(speech) if speech is not None else 0) + len(self.close_ids) + max_new,
            independent=len(scene.lines) == 1,
        )
        if len(scene.lines) == 1:
            self.native.clear(1)
            self.native.tokens(prefix, 1, 0, False)
        else:
            if self.cached_document != scene.lines:
                self.native.clear(1)
                self.native.clear(0)
                self.native.tokens(prefix, 0, 0, False)
                self.cached_document = scene.lines
            self.native.fork_prefix()
        self.native.tokens(target, 1, pos, False)
        pos += len(target)
        if speech is not None:
            self.native.acoustic(speech, pos)
            pos += len(speech)
        self.native.tokens(self.close_ids, 1, pos, True)
        return self.complete_native(pos + len(self.close_ids), max_new, single_line)

    def translate_audio(self, frame, terms, history):
        # The user turn ends with acoustic embeddings; even the retry consumes them.
        hint = "只翻譯接下來的日語音訊。"
        if terms:
            hint += "\n若聽到以下詞語，使用指定譯名：" + json.dumps(terms, ensure_ascii=False)
        base = self.chat_open + self.instruction + self.after_scene + hint
        prefix = self.ids(base)
        while history:
            candidate = self.ids(base + "\n前文中譯僅供參考：" + " ｜ ".join(history))
            if len(candidate) + len(frame) + len(self.close_ids) + 80 <= self.context_limit:
                prefix = candidate
                break
            history = history[1:]

        def candidates():
            for source, constrained in (("audio_only", False), ("audio_only_retry", True)):
                self.reserve(len(prefix) + len(frame) + len(self.close_ids) + 80, independent=True)
                self.native.clear(1)
                self.native.tokens(prefix, 1, 0, False)
                self.native.acoustic(frame, len(prefix))
                end = len(prefix) + len(frame)
                self.native.tokens(self.close_ids, 1, end, True)
                yield source, self.complete_native(end + len(self.close_ids), 80, constrained)

        return choose_subtitle(candidates(), converter=self.converter)

    def direct_translation(self, target, glossary_hint="", *, veto=None):
        prompt = self.ids(self.direct_prompt(target, glossary_hint))
        self.reserve(len(prompt) + 80, independent=True)
        self.native.clear(1)
        self.native.tokens(prompt, 1, 0, True)
        return self.complete_native(len(prompt), 80, True, veto)


if __name__ == "__main__":
    from onsei.s2tt import project_track

    project_track(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
