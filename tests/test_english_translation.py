"""Exercise English through the same job, version, editor and export paths as Chinese."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from onsei.catalog import NAILONG_Q5, S2TT_MODEL, translation_targets
from onsei.delivery import delivery_file, prepare_delivery
from onsei.domain import Cue, Track, subtitle_en
from onsei.global_preferences import load_global, save_global
from onsei.preferences import DEFAULT_STYLES, effective_glossary, updated_preferences
from onsei.storage import Store
from onsei.translation_adapters import build_prompt
from onsei.translation_pipeline import process_translation
from onsei.view import track_view

INDEX = "index-translate-9b"
SFT48 = "index-translate-ownsei-sft48-q4-k-m"


@pytest.fixture
def project(tmp_path):
    store = Store.create(tmp_path / "project", "English subtitles")
    track = Track(
        id="t",
        name="Track 01",
        source=str(tmp_path / " 01 ことば！.wav"),
        sha256="test",
        duration_ms=4000,
        sample_rate=16000,
        channels=1,
    )
    store.save_track(track)
    store.replace_cues(
        track,
        "v",
        [
            Cue(
                id=str(i),
                track_id="t",
                version="v",
                ordinal=i,
                start_ms=i * 1500,
                end_ms=i * 1500 + 1400,
                ja_raw=ja,
                zh_auto=zh,
                translation_status="translated",
            )
            for i, (ja, zh) in enumerate([("レン、お帰り", "蓮，歡迎回來"), ("そうなの？", "是嗎？")])
        ],
    )
    return store


@pytest.fixture
def model(monkeypatch):
    requests = []

    class Engine:
        def __init__(self, name, directory, **options):
            self.name = name

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def generate(self, data):
            requests.append(data)
            translations = {"レン、お帰り": "Welcome home, Ren.", "そうなの？": "Really?"}
            return json.dumps([{"id": row["id"], "text": translations[row["text"]]} for row in data["lines"]])

        def execution_metadata(self):
            return {}

        def record(self, *args, **kwargs):
            pass

    monkeypatch.setattr("onsei.translation_pipeline.Llama", Engine)
    return requests


def run_en(project, **options):
    return process_translation(
        project, "t", INDEX, lambda _: None, translation_settings={"target_language": "en"}, **options
    )["draft"]


def test_language_isolation_through_selection_manual_edits_and_resume(project, model, monkeypatch):
    # Selected translation operates on the batches containing the requested lines.
    monkeypatch.setattr("onsei.translation.document_batches", lambda cues: [[c] for c in cues])
    chinese = project.input_snapshot("t")["result_id"]
    project.edit("0", {"zh_override": "校訂過的中文"})
    snapshot = project.input_snapshot("t")
    partial = run_en(project, snapshot=snapshot, selected=["1"])
    assert project.run_metadata(partial)["status"] == "partial"
    assert project.run_metadata(partial)["parent_result_id"] is None
    assert [c.zh for c in project.cues("t")] == [None, "Really?"]
    run_en(project, snapshot=snapshot, selected=["1"], outputs={"draft": partial})
    english = run_en(project)
    assert project.run_metadata(english)["parent_result_id"] == partial
    assert [c.zh for c in project.cues("t")] == ["Welcome home, Ren", "Really?"]
    compact = track_view(project, "t", compact=True)
    assert compact["cues"][0]["translated_text"] == "Welcome home, Ren"
    project.edit("0", {"zh_override": "Welcome home, Ren!"})
    project.activate_translation("t", chinese)
    assert project.cues("t")[0].zh == "校訂過的中文"
    project.activate_translation("t", english)
    assert project.cues("t")[0].zh == "Welcome home, Ren!"
    assert all(req["target_language"] == "en" and not req.get("automatic_names") for req in model)
    project.update_settings({"glossary_entries": {"レン": "蓮君"}})
    assert project.run_metadata(english)["status"] == "completed"
    assert project.cues("t")[1].translation_status == "translated"
    project.update_settings({"glossary_entries_en": {"レン": "Ren"}})
    assert project.run_metadata(english)["status"] == "stale"
    assert project.cues("t")[0].zh == "Welcome home, Ren!"
    assert project.cues("t")[1].translation_status == "stale"


def test_legacy_annotations_and_inline_metadata_stay_with_their_result(project, model):
    english = run_en(project)
    with project.db(write=True) as db:
        cue = Cue.model_validate_json(db.execute("SELECT payload FROM cues WHERE id='0'").fetchone()[0])
        cue.provenance["review"] = {"language": "zh-Hant"}
        cue.review_flags = ["timing", "translation_old"]
        db.execute("UPDATE cues SET payload=? WHERE id='0'", (cue.model_dump_json(),))
        raw = db.execute(
            "SELECT payload FROM translation_cues WHERE result_id=? AND cue_id='0'", (english,)
        ).fetchone()[0]
        value = json.loads(raw)
        value.pop("batch_ref")
        value["translation"] = {"target_language": "en", "document_history": ["Long context"]}
        value["translation_flags"] = ["translation_current"]
        db.execute(
            "UPDATE translation_cues SET payload=? WHERE result_id=? AND cue_id='0'",
            (json.dumps(value), english),
        )
        direct = project._read_version_cue(db, cue.model_dump_json())
    for cue in [direct, project.cues("t")[0], Cue.model_validate(project.input_snapshot("t")["cues"][0])]:
        assert "review" not in cue.provenance
        assert cue.review_flags == ["timing", "translation_current"]
        assert cue.provenance["translation"]["document_history"] == ["Long context"]
    compact = project.input_snapshot("t", result_id=english, diagnostics=False)["cues"][0]
    assert compact["provenance"]["translation"] == {"target_language": "en"}


def test_job_freezes_target_terms_prompt_and_history(project):
    save_global({"レン": "蓮"}, 0, english={"レン": "Ren", "光": "Hikari"})
    project.update_settings({"glossary_entries_en": {"レン": "Ren-chan"}, "notes": "Radio club"})
    project.update_settings(
        updated_preferences(project.settings(), {"translation_styles": {"en": "Use spoken English."}})
    )
    job = project.new_job(
        "translate",
        {
            "translation": INDEX,
            "translation_settings": {"target_language": "en"},
            "translation_options": {"names": True, "history": True},
            "track_ids": ["t"],
        },
    )
    frozen = job["options"]["translation_settings"]
    assert frozen["translation_style"] == "Use spoken English."
    assert job["options"]["translation_options"]["names"] is False
    data = {
        **frozen,
        **job["options"]["translation_context"],
        "lines": [{"id": "x", "text": "レンと光"}],
        "before": ["誰？"],
        "after": ["そうだよ"],
        "document_history": [{"id": "1", "ja": "はい", "en": "Yes"}],
    }
    save_global([], 1, english={"レン": "Wrong"})
    assert effective_glossary(data, ["レンと光"]) == {"レン": "Ren-chan", "光": "Hikari"}
    assert load_global()["glossary_entries_en"][0]["en"] == "Wrong"
    for name in (INDEX, NAILONG_Q5, "index-nativelong-9b"):
        prompt, _, ids = build_prompt(name, data)
        assert ids == {"1": "x"}
        assert all(
            item in prompt
            for item in ("English", "Radio club", "Ren-chan", "Hikari", "Yes", "誰？", "そうだよ")
        )
        assert "蓮" not in prompt and DEFAULT_STYLES["zh-Hant"] not in prompt
    assert project.settings()["target_language"] == "zh-Hant"


@pytest.mark.parametrize("name", [S2TT_MODEL, SFT48])
def test_unsupported_models_rejected_before_job_or_download(project, name):
    assert "en" not in translation_targets(name)
    for action in ["translate", "run", "speech_translate"] if name == S2TT_MODEL else ["translate", "run"]:
        with pytest.raises(ValueError, match="does not support translation to en"):
            project.new_job(
                action,
                {"translation": name, "translation_settings": {"target_language": "en"}, "track_ids": ["t"]},
            )
    assert project.jobs() == []


def test_english_exports_use_selected_result_and_ignore_chinese_conversion(project, model):
    english = run_en(project)
    chosen = [{"track_id": "t", "version": "v", "result_id": english}]
    result = prepare_delivery(
        project,
        chosen,
        ["translated", "bilingual"],
        ["vtt", "srt", "lrc", "ass", "txt", "jsonl"],
        chinese="zh-Hans",
        language_tag=True,
    )
    assert result["has_zip"] and not result["tracks"][0]["error"]
    outputs = {
        name: delivery_file(project, result["id"], i)[0].read_text(encoding="utf-8-sig")
        for i, name in enumerate(result["files"])
    }
    stem = Path(project.track("t").source).stem
    for kind in ("vtt", "srt", "lrc", "ass", "txt"):
        assert "Welcome home, Ren" in outputs[f"en/{stem}.en.{kind}"]
        assert all(t in outputs[f"bilingual/{stem}.en.{kind}"] for t in ("レン、お帰り", "Welcome home, Ren"))
    raw = [json.loads(line) for line in outputs[f"{stem}.jsonl"].splitlines()]
    assert raw[0]["target_language"] == "en" and raw[0]["translated_text"] == "Welcome home, Ren"
    untagged = prepare_delivery(project, chosen, ["translated"], ["vtt"])
    assert untagged["files"] == [stem + ".vtt"]


def test_english_public_api_and_manual_override(project, monkeypatch, tmp_path, model):
    import onsei.api as api

    monkeypatch.setattr("onsei.project_registry.REGISTRY", tmp_path / "web" / "index.db")
    client = TestClient(api.app, base_url="http://127.0.0.1")
    pid = client.post("/api/projects", json={"title": "Original", "path": str(project.path)}).json()["id"]
    root = f"/api/projects/{pid}"
    assert client.get(root).json()["settings"]["target_language"] == "zh-Hant"
    assert client.patch(
        root + "/settings", json={"target_language": "en", "glossary_entries_en": {"レン": "Ren"}}
    ).is_success
    target = client.get(root).json()["settings"]
    assert target["target_language"] == "en" and target["translation_style"] == DEFAULT_STYLES["en"]
    run_en(project)
    cue = client.get(root + "/tracks/t/cues").json()[0]
    result = client.patch(
        root + "/cues/0",
        json={
            "revision": cue["revision"],
            "translation_version": cue["provenance"]["translation_version"],
            "changes": {"translated_override": "Hi, Ren!"},
        },
    )
    assert result.is_success and result.json()["translated_text"] == "Hi, Ren!"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Welcome home.", "Welcome home"),
        ("Wait, really?", "Wait, really?"),
        ("Wait...", "Wait..."),
        ("“Over here,”", "“Over here”"),
        ("It’s in the U.S.", "It’s in the U.S."),
        ("Ask Dr.", "Ask Dr."),
        ("First.\nSecond!", "First\nSecond!"),
    ],
)
def test_subtitle_english_punctuation(text, expected):
    assert subtitle_en(text) == expected
