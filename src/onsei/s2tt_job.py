"""Local GPU speech translation through the release job and result stores."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from onsei.catalog import S2TT_MODEL, S2TT_REVISION
from onsei.models import model_dir
from onsei.processes import stop_process
from onsei.s2tt_bundle import QFORMER_LABELS, read_acoustic_bundle, verify_gguf
from onsei.translation_config import SPEECH_PROMPT_VERSION, model_config
from onsei.translation_policy import HONORIFICS
from onsei.preferences import TARGETS, effective_style
from onsei.util import ROOT, STATE, atomic_json, digest

EVENT = "OWNSEI_S2TT "


def segment_audio(store, track, generation, progress):
    from onsei.audio import pcm, pcm_use_lock
    from onsei.backend import current, execution_scope
    from onsei.domain import Cue
    from onsei.segmentation import regions

    from onsei.s2tt_bundle import require_audio_only

    require_audio_only()
    settings = {"min_silence_ms": 350, "pad_ms": 120, "max_region_ms": 8000}
    version = digest([track.sha256, "s2tt-audio", settings, generation])[:16]
    if store.cues(track.id, version):
        store.activate_transcript(track.id, version)
        return
    cache = store.path / "cache" / track.id / "s2tt-audio"
    with pcm_use_lock(store, track), execution_scope({**current(), "vad_engine": "firered"}):
        spans, info = regions(pcm(store, track), cache, track.duration_ms, settings, progress)
    cues = [
        Cue(id=f"{track.id}-{version}-{i:05d}", track_id=track.id, version=version, ordinal=i,
            start_ms=span["start_ms"], end_ms=span["end_ms"], ja_raw="", timing_status="vad",
            provenance={"model": "s2tt-audio", "segmentation": info})
        for i, span in enumerate(spans)
    ]
    store.replace_cues(track, version, cues)


def speech_instruction(settings):
    notes = settings.get("notes", "")
    if settings.get("audio_only"):
        return (
            f"請聽日語錄音，只輸出本段語音的一行{TARGETS[settings['target_language']]}字幕。"
            + "\n" + effective_style(settings) + "\n" + HONORIFICS
            + ("\n作品備註：" + notes if notes else "")
        )
    return (
        f"請參考整幕日文和目標句的發音，只把目標句譯成一行{TARGETS[settings['target_language']]}字幕。"
        + "\n"
        + effective_style(settings)
        + "\n"
        + HONORIFICS
        + ("\n作品備註：" + notes if notes else "")
        + "\n日文上下文只供理解。只輸出目標句的譯文。"
    )


def write_features(rows, haas_path, directory):
    inputs, output = directory / "rows.json", directory / "features.pt"
    atomic_json(inputs, rows)
    subprocess.run(
        [
            str(STATE / "haas/bin/python"),
            "-c",
            "import sys,json,torch; from onsei.s2tt import extract; "
            "torch.save(extract(sys.argv[1], json.load(open(sys.argv[2]))), sys.argv[3])",
            str(haas_path),
            str(inputs),
            str(output),
        ],
        check=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )
    return output


def worker_events(request):
    from onsei.s2tt_bundle import packaged_extension
    vulkan = request["device"].startswith("Vulkan")
    runtime = "s2tt-vulkan" if vulkan else "training"
    python = sys.executable if vulkan and packaged_extension() else str(STATE / runtime / "bin/python")
    with tempfile.TemporaryDirectory(prefix="ownsei-s2tt-") as directory:
        inputs = Path(directory) / "input.json"
        atomic_json(inputs, request)
        process = subprocess.Popen(
            [python, "-u", "-m", "onsei.s2tt_job", str(inputs)],
            env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8"},
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            for line in process.stdout:
                if line.startswith(EVENT):
                    yield json.loads(line[len(EVENT) :])
                else:
                    print(line, end="", flush=True)
            if code := process.wait():
                raise RuntimeError(f"Q5_K_M 翻譯程序中止（{code}），請查看任務紀錄")
        finally:
            stop_process(process)
            process.stdout.close()


def translate_track(session, track_id, selected, progress):
    from contextlib import closing
    from onsei.audio import pcm, pcm_use_lock
    from onsei.preferences import effective_glossary, converter_for

    cues = session.cues(track_id)
    if not cues:
        raise ValueError("No Japanese transcript")
    selected = set(selected or [])
    if selected - {cue.id for cue in cues}:
        raise ValueError("Selected cues are not in the active transcript")
    settings = session.settings()
    style = settings["translation_style"]
    options = settings["translation_options"]
    audio_only = settings.get("audio_only", False)
    if options["names"] and not audio_only:
        from onsei.translation_names import shared_name_memory

        names = session.store.run_metadata(session.identity).get("automatic_names")
        if names is None:
            names = shared_name_memory(session.store, [cue.ja for cue in cues])
            session.store.update_run(session.identity, automatic_names=names)
        settings = {**settings, "automatic_names": names}
    lines = ["" if audio_only else cue.ja for cue in cues]
    cue_terms = [
        {} if audio_only else effective_glossary(settings, [line], include_unmatched_project=False)
        for line in lines
    ]
    pending, targets = {}, []
    for index, cue in enumerate(cues):
        if (selected and cue.id not in selected) or cue.zh_override is not None:
            continue
        previous = cue.provenance.get("translation", {})
        if cue.translation_status == "translated" and previous.get("run_id") == session.identity:
            continue
        terms = cue_terms[index]
        nearby = {}
        for offset in (-1, 1, -2, 2, -3):
            neighbor = index + offset
            if 0 <= neighbor < len(cues):
                nearby.update(cue_terms[neighbor])
        targets.append(
            {
                "id": cue.id,
                "index": index,
                "start_ms": cue.start_ms,
                "end_ms": cue.end_ms,
                "terms": terms,
                "nearby_terms": {ja: zh for ja, zh in nearby.items() if ja not in terms},
            }
        )
        pending[cue.id] = cue
    if not pending:
        return
    language = settings["target_language"]
    instruction = speech_instruction(settings)
    total = len(pending)
    track = session.track(track_id)
    with pcm_use_lock(session.store, track), ExitStack() as stack:
        from onsei.backend import current
        from onsei.s2tt_bundle import speech_device

        from onsei.terminology import project_terms

        converter = converter_for(settings)
        request = {
            "audio_only": audio_only,
            "audio_terms": {ja: converter.convert(zh) for ja, zh in project_terms(settings).items() if zh} if audio_only else {},
            "device": speech_device(current()["llm_device"]),
            "bundle": str(model_dir(S2TT_MODEL)),
            "audio": str(pcm(session.store, track).resolve()),
            "lines": lines,
            "targets": targets,
            "instruction": instruction,
            "language": language,
            "options": options,
            "history": {
                str(i): c.zh
                for i, c in enumerate(cues)
                if options["history"]
                and c.zh
                and (
                    c.zh_override is not None
                    or c.provenance.get("translation", {}).get("run_id") == session.identity
                )
            },
        }
        events = stack.enter_context(closing(worker_events(request)))
        for event in events:
            if "message" in event:
                progress({"stage": "translation", "message": event["message"]})
                continue
            cue = pending.pop(event["id"])
            result = event["result"]
            text = result["subtitle"]
            cue.zh_auto = text or None
            cue.translation_status = "translated" if cue.zh_auto else "failed"
            cue.review_flags = [f for f in cue.review_flags if not f.startswith("translation_")]
            if result["needs_format_review"]:
                cue.review_flags.append("translation_format_review")
            if result.get("needs_dialogue_review"):
                cue.review_flags.append("translation_dialogue_question")
            if result.get("needs_glossary_review"):
                cue.review_flags.append("translation_glossary_question")
            cue.provenance.pop("review", None)
            cue.provenance["translation"] = {
                "model": S2TT_MODEL,
                "revision": S2TT_REVISION,
                "prompt_version": SPEECH_PROMPT_VERSION,
                "run_id": session.identity,
                "config": model_config(S2TT_MODEL, settings),
                "target_language": settings["target_language"],
                "translation_style": style,
                "system_instruction_sha256": digest(instruction),
                **{k: v for k, v in result.items() if k != "subtitle"},
            }
            if not session.save_generated(cue, cue.revision):
                progress({"message": f"{cue.id} 已被修改，略過舊推論結果"})
            done = total - len(pending)
            progress(
                {
                    "stage": "translation",
                    "message": f"Q5_K_M 已處理 {done}/{total} 句",
                    "fraction": done / total,
                }
            )
    if pending:
        raise RuntimeError(f"Q5_K_M 尚有 {len(pending)} 句未回傳")


def vulkan_inputs(path, manifest, rows, spans, send, request):
    from onsei.backend import binary
    from onsei.s2tt_vulkan import AcousticModel
    from onsei.s2tt_gguf import GGUFTranslator
    import numpy as np

    device = request["device"]
    choice = request["options"].get("qformer", "hant-a")
    send(message=f"{device} 擷取 Haas-ja 特徵與 Q-Former（{QFORMER_LABELS[choice]}）語音向量")
    with tempfile.TemporaryDirectory(prefix="ownsei-vulkan-audio-") as temp:
        directory = Path(temp)
        with ThreadPoolExecutor(max_workers=1) as pool:
            checksum = pool.submit(verify_gguf, path)
            acoustic = AcousticModel(path, binary("llama").parent, device, choice)
            acoustic.project_track(request["audio"], rows, spans, directory)
            del acoustic  # Release acoustic weights before loading the 9B decoder.
            checksum.result()
        send(message=f"{device} 載入 Nailong Q5_K_M")
        decoder = GGUFTranslator(
            path,
            manifest,
            request["instruction"],
            request["language"],
            request["options"]["context"],
            device=device,
        )
        for i, (first, end) in enumerate(spans):
            embedding = None
            if first < end:
                saved = directory / f"cue-{i}.npy"
                embedding = np.load(saved, allow_pickle=False)
                saved.unlink()
            yield decoder, embedding


def track_inputs(path, manifest, rows, spans, send, request):
    if not rows:
        verify_gguf(path)
        for _ in spans:
            yield None, None
        return
    if request["device"].startswith("Vulkan"):
        yield from vulkan_inputs(path, manifest, rows, spans, send, request)
        return
    send(message="擷取整軌字幕的 Haas-ja 語音特徵")
    with tempfile.TemporaryDirectory(prefix="ownsei-q5-audio-") as temp:
        work = Path(temp)
        # The acoustic weights are verified already. Check the separate decoder during extraction.
        with ThreadPoolExecutor(max_workers=1) as pool:
            checksum = pool.submit(verify_gguf, path)
            features = write_features(rows, path, work)
            checksum.result()
        atomic_json(work / "spans.json", spans)
        send(message="以 Q-Former 投影語音特徵")
        command = [sys.executable, "-m", "onsei.s2tt_gguf", str(path), str(work), request["options"].get("qformer", "hant-a")]
        with subprocess.Popen(command) as projector:
            try:
                # Both runtimes can import CPU code now. Keep their GPU allocations sequential.
                import torch
                from onsei.s2tt_gguf import GGUFTranslator

                if code := projector.wait():
                    raise subprocess.CalledProcessError(code, command)
            finally:
                stop_process(projector)
        features.unlink()
        send(message="載入 Nailong Q5_K_M")
        model = GGUFTranslator(
            path, manifest, request["instruction"], request["language"], request["options"]["context"]
        )
        for index, (first, end) in enumerate(spans):
            speech = None
            if first < end:
                cue_file = work / f"cue-{index}.pt"
                speech = torch.load(cue_file, map_location="cpu", weights_only=True).float().numpy()
                cue_file.unlink()
            yield model, speech


def previous_lines(lines, index, accepted):
    from onsei.context import DOCUMENT_CONFIG

    rows = []
    size = 0
    for i in range(index - 1, max(-1, index - DOCUMENT_CONFIG["history_cues"] - 1), -1):
        if i not in accepted:
            break
        size += len(lines[i]) + len(accepted[i])
        if size > DOCUMENT_CONFIG["history_chars"]:
            break
        rows.append([lines[i], accepted[i]])
    return rows[::-1]


def run_worker(request):
    from onsei.s2tt_data import MAX_SECONDS, Scene

    def send(**event):
        print(EVENT + json.dumps(event, ensure_ascii=False), flush=True)

    path = Path(request["bundle"])
    send(message="校驗 Q5_K_M 模型包")
    manifest = read_acoustic_bundle(path)
    lines = tuple(request["lines"])
    rows, spans = [], []
    for target in request["targets"]:
        first = len(rows)
        if request.get("audio_only") or lines[target["index"]].strip():
            start, end = target["start_ms"], target["end_ms"]
            # Balance the windows so the last one is not a few milliseconds long.
            count = (end - start + MAX_SECONDS * 1000 - 1) // (MAX_SECONDS * 1000)
            for part in range(count):
                rows.append(
                    {
                        "audio": request["audio"],
                        "start_ms": start + (end - start) * part // count,
                        "end_ms": start + (end - start) * (part + 1) // count,
                    }
                )
        spans.append((first, len(rows)))
    accepted = {int(i): text for i, text in request["history"].items()}
    inputs = track_inputs(path, manifest, rows, spans, send, request)
    for target, (model, frame) in zip(request["targets"], inputs, strict=True):
        if frame is not None:
            i = target["index"]
            history = previous_lines(lines, i, accepted) if request["options"]["history"] else []
            if request.get("audio_only"):
                result = model.translate_audio(frame, request["audio_terms"], [zh for _, zh in history])
            else:
                result = model.translate(
                    Scene(lines, i, i, lines[i]),
                    frame,
                    terms=target["terms"],
                    nearby_terms=target["nearby_terms"],
                    history=history,
                )
            if request["options"]["history"] and result["subtitle"]:
                accepted[i] = result["subtitle"]
        else:
            result = {"subtitle": None, "needs_format_review": True, "format_flags": {"source": ["empty"]}}
        send(id=target["id"], result=result)


if __name__ == "__main__":
    run_worker(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
