from onsei.s2tt_data import Scene, subtitle_flags
from onsei.s2tt_gguf import GGUFTranslator


def test_cue_instruction_uses_target_language_and_preserves_japanese():
    scene = Scene(("声が聞こえる？", "大丈夫です"), 0, 0, "声が聞こえる？")
    renderer = GGUFTranslator.__new__(GGUFTranslator)
    for language, label, tag, other_label in (
        ("zh-Hant", "台灣繁體中文字幕", "待譯句", "简体中文"),
        ("zh-Hans", "简体中文字幕", "待译句", "繁體中文"),
    ):
        renderer.language = language
        prompt = renderer.target_prompt(scene)
        assert label in prompt
        assert f"〈{tag}〉{scene.target}〈/{tag}〉" in prompt
        assert "第1至1行" in prompt
        assert other_label not in prompt


def test_simplified_prompt_fragments_are_filtered():
    assert "markup" in subtitle_flags("译文：听得到吗？", "eos")
    assert "markup" in subtitle_flags("〈待译句〉你好", "eos")
    assert not subtitle_flags("你听得到吗？", "eos")


def test_condensed_speech_is_only_used_after_normal_attempts_fail():
    from onsei.preferences import converter_for
    from onsei.s2tt_data import choose_subtitle

    options = dict(repeated_source="ほらほらくるくる", converter=converter_for({"target_language": "zh-Hant"}))
    audio = ("audio", {"prediction": "來來來，轉轉轉", "stop": "eos"})
    ordinary = ("text_only", {"prediction": "來，轉一轉", "stop": "eos"})
    result = choose_subtitle([audio, ordinary], **options)
    assert (result["subtitle_source"], result["subtitle"]) == ("text_only", "來，轉一轉")
    result = choose_subtitle([audio], diagnostics=True, **options)
    assert (result["subtitle_source"], result["subtitle"]) == ("audio_condensed", "來來，轉轉")
    assert result["attempts"]["audio"] == audio[1]
    assert result["format_flags"] == {"audio": ["repeated"], "audio_condensed": []}


def test_condensed_speech_cannot_hide_format_errors_or_drop_a_required_name():
    from onsei.preferences import converter_for
    from onsei.s2tt_data import choose_subtitle

    converter = converter_for({"target_language": "zh-Hant"})
    for ja, zh, stop, terms in (
        ("大丈夫です", "來來來", "eos", {}),
        ("ほらほら", "來來來", "limit", {}),
        ("ほらほら", "字幕：來來來", "eos", {}),
        ("ほらほら", "來來來。\n老師", "eos", {}),
        ("ほらほら", "來來來", "eos", {"ほら": "來來來"}),
        ("ほらほら", "快點" * 30, "eos", {}),
    ):
        result = choose_subtitle(
            [("audio", {"prediction": zh, "stop": stop})],
            converter=converter, repeated_source=ja, terms=terms,
        )
        assert result["subtitle"] is None


def test_audio_only_worker_translates_empty_japanese_without_a_text_fallback(monkeypatch, tmp_path, capsys):
    import json
    from onsei import s2tt_job

    class Decoder:
        def translate_audio(self, frame, glossary, history):
            assert frame == "embedding" and glossary == {"先生": "老師"} and history == []
            return {"subtitle": "早安", "subtitle_source": "audio_only"}

    def inputs(path, manifest, rows, spans, send, request):
        assert spans == [(0, 1)] and [(r["start_ms"], r["end_ms"]) for r in rows] == [(100, 900)]
        yield Decoder(), "embedding"

    monkeypatch.setattr(s2tt_job, "read_acoustic_bundle", lambda path: {})
    monkeypatch.setattr(s2tt_job, "track_inputs", inputs)
    s2tt_job.run_worker({
        "bundle": str(tmp_path), "audio": "clip.wav", "audio_only": True,
        "audio_terms": {"先生":"老師"}, "lines":[""], "history": {},
        "targets":[{"id":"a","index":0,"start_ms":100,"end_ms":900}], "options":{"history":False},
    })
    event = json.loads(capsys.readouterr().out.splitlines()[-1].removeprefix(s2tt_job.EVENT))
    assert event["id"] == "a" and event["result"]["subtitle"] == "早安"


def test_audio_only_requires_development_checkout(monkeypatch, tmp_path):
    import pytest
    from onsei import s2tt_bundle
    from onsei.storage import Store

    monkeypatch.setattr(s2tt_bundle, "ROOT", tmp_path)
    assert not s2tt_bundle.audio_only_available()
    (tmp_path / ".git").write_text("gitdir: ../worktrees/ownsei")
    assert s2tt_bundle.audio_only_available()
    (tmp_path / "release.json").write_text("{}")
    assert not s2tt_bundle.audio_only_available()
    with pytest.raises(ValueError, match="僅在開發版"):
        Store.new_job(None, "speech_translate", {})
