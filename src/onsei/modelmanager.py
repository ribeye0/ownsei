"""Global model inventory and durable, isolated preparation jobs."""

import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from contextlib import closing
from filelock import FileLock, Timeout
from onsei import models
from onsei.catalog import translation_targets
from onsei.user_paths import workspace_dir, config_dir, download_cache, library_setting, locks_dir, models_dir
from onsei.environment import llama_binary
from onsei.processes import alive, process_identity, process_owned, spawn_options, signal_group
from onsei.project_paths import project_location
from onsei.catalog import NAILONG_Q5, S2TT_MODEL, SHARED_Q5_FILES
from onsei.storage import ConflictError, Store
from onsei.util import ROOT, STATE, atomic_json, gpu_lock_path

BASIC = [models.DEFAULT_ASR, "firered-vad", models.DEFAULT_TRANSLATION]
INFO = models.MODEL_INFO
ACTIVE = {"queued", "running"}


def paths(name):
    if name not in models.REGISTRY:
        raise ValueError("Unknown model")
    directory = STATE / "model-jobs"
    directory.mkdir(parents=True, exist_ok=True)
    return (directory, directory / (name + ".json"))


def live_download(state):
    return state.get("status") in ACTIVE and (
        alive(state) or (not state.get("pid") and time.time() - state["started_at"] < 20)
    )


def read_job(name):
    _, path = paths(name)
    with FileLock(STATE / "model-submit.lock"):
        try:
            state = json.loads(path.read_text())
            origin = state.get("library") or (
                str(config_dir() / "models") if library_setting().exists() else None
            )
            if origin and origin != str(models_dir()) and not live_download(state):
                return None
        except FileNotFoundError:
            return None
        if (path.parent / (state["id"] + ".cancel")).exists():
            state.update(status="cancelled", message="已取消；保留可續傳的檔案")
            return state
        if state["status"] in ACTIVE and (not alive(state)):
            if state.get("pid") or time.time() - state["started_at"] > 20:
                state.update(
                    status="interrupted",
                    error="模型準備程序已中斷；重試會沿用可續傳的檔案",
                    updated_at=time.time(),
                )
                atomic_json(path, state)
        return state


def bytes_on_disk(path):
    size = 0
    for file in path.rglob("*"):
        try:
            if file.is_file() and not file.is_symlink():
                size += file.stat().st_size
        except FileNotFoundError:
            continue  # A downloader can publish or rename a file during polling.
    return size


def installed(name):
    return models.check_manifest(name, verify=False)


def runtime_ready(name):
    kind = models.REGISTRY[name][2]
    if kind == "s2tt":
        from onsei.s2tt_bundle import runtime_ready as speech_ready

        return speech_ready()
    if kind == "speech":
        from onsei.backend import binary

        try:
            return binary("speech").is_file()
        except ValueError:
            return False
    if kind == "vad":
        return models.vad_runtime_ready()
    return llama_binary() is not None


def shared_model_bytes(name=None):
    """The library total counts one physical file for the two model entries."""
    shared = 0
    from onsei.s2tt_shared import HAAS_FILE
    pairs = [(NAILONG_Q5, f) for f in SHARED_Q5_FILES] + [(models.DEFAULT_ASR, HAAS_FILE)]
    for peer, filename in pairs:
        if name not in (None, peer, S2TT_MODEL):
            continue
        text = models.model_dir(peer) / filename
        speech = models.model_dir(S2TT_MODEL) / filename
        try:
            if text.samefile(speech):
                shared += text.stat().st_size
        except FileNotFoundError:
            continue
    return shared


def catalog():
    result = []
    roles = {"asr": 0, "translation": 1, "names": 2, "vad": 3}
    order = sorted(models.REGISTRY, key=lambda name: (name not in BASIC, roles[INFO[name][1]]))
    for name in order:
        repo, revision, kind = models.REGISTRY[name]
        label, role, parameters, format_, size, vram = INFO[name]
        have = installed(name)
        runtime_ok = runtime_ready(name)
        job = read_job(name)
        location = models.model_dir(name)
        extra = {"target_languages": translation_targets(name)} if role == "translation" else {}
        if kind == "s2tt":
            from onsei.s2tt_bundle import QFORMER_HASHES, audio_only_available

            extra["audio_only_available"] = audio_only_available()
            try:
                receipt = json.loads((location / "onsei-model.json").read_text())["sha256"] if have else {}
            except (FileNotFoundError, ValueError, KeyError):
                receipt = {}
            extra["qformers"] = (["hant-a"] if "model.safetensors" in receipt else []) + [
                key for key, digest in QFORMER_HASHES.items()
                if receipt.get(f"qformer-{key}.safetensors") == digest
            ]
        result.append(
            {
                **extra,
                "id": name,
                "name": label,
                "role": role,
                "parameters": parameters,
                "format": format_,
                "basic": name in BASIC,
                "repo": repo,
                "revision": revision,
                "url": (
                    f"https://github.com/{repo}/tree/{revision}/convert/out"
                    if kind == "vad"
                    else f"https://huggingface.co/{repo}/tree/{revision}"
                ),
                "license_url": (
                    "https://github.com/FireRedTeam/FireRedVAD/blob/main/LICENSE"
                    if kind == "vad"
                    else f"https://huggingface.co/{repo}/blob/{revision}/README.md"
                ),
                "download_bytes_estimate": int(size * 10**9),
                "vram_estimate": vram,
                "installed": have,
                "runtime_ready": runtime_ok,
                "ready": have
                and runtime_ok
                and not (job and (job["status"] in ACTIVE or job["status"] == "failed")),
                "dependencies": [],
                "path": str(location),
                "bytes": bytes_on_disk(location),
                "source_bytes": bytes_on_disk(download_cache() / "downloads" / name)
                + bytes_on_disk(models_dir() / ".sources" / name),
                "job": job,
            }
        )
    from onsei.model_library import library_info

    indexed = {row["id"]: row for row in result}
    for name, peer in ((NAILONG_Q5, S2TT_MODEL), (S2TT_MODEL, NAILONG_Q5)):
        if indexed[peer]["installed"]:
            indexed[name]["download_bytes_estimate"] -= sum(models.S2TT_HUB_SIZES[n] for n in SHARED_Q5_FILES)
    from onsei.s2tt_shared import HAAS_FILE, TOKENIZER_FILES
    if indexed[S2TT_MODEL]["installed"] and (models.model_dir(S2TT_MODEL) / HAAS_FILE).is_file():
        indexed[models.DEFAULT_ASR]["download_bytes_estimate"] = 0
    if indexed[models.DEFAULT_ASR]["installed"] and not (models.model_dir(S2TT_MODEL) / "model.safetensors").exists():
        indexed[S2TT_MODEL]["download_bytes_estimate"] -= sum(models.S2TT_HUB_SIZES[n] for n in ("model.safetensors", *TOKENIZER_FILES))
    used = sum(row["bytes"] for row in result) - shared_model_bytes()
    return {"models": result, "basic": BASIC, "library": {**library_info(), "used_bytes": max(0, used)}}


def start_download(names, *, s2tt_pack=None):
    try:
        with FileLock(locks_dir() / "library-change.lock", timeout=0):
            return _start_download(names, s2tt_pack)
    except Timeout as error:
        raise ConflictError("正在更換模型庫，請稍後再下載") from error


def _start_download(names, s2tt_pack=None):
    if not names or len(names) > len(models.REGISTRY) or any((n not in models.REGISTRY for n in names)):
        raise ValueError("請選擇已登錄的模型")
    requested = list(dict.fromkeys(names))
    if s2tt_pack is not None:
        pack = Path(s2tt_pack).expanduser()
        if models.S2TT_MODEL not in requested or not pack.is_absolute() or pack.suffix.lower() != ".zip" or not pack.is_file():
            raise ValueError("請選擇本機的 Ownsei S2TT Q5 模型 ZIP")
        s2tt_pack = str(pack.resolve())
    if library_setting().exists() and not models_dir().is_dir():
        raise ValueError("模型庫無法使用，請連接磁碟或更換位置")
    # Check the combined selection before creating any jobs or child processes.
    models.check_prepare_space(requested, s2tt_pack=s2tt_pack)
    STATE.mkdir(parents=True, exist_ok=True)
    states = []
    with FileLock(STATE / "model-submit.lock"):
        for name in requested:
            directory, path = paths(name)
            old = json.loads(path.read_text()) if path.exists() else None
            if old and live_download(old):
                states.append(old)
                continue
            import uuid

            identity = uuid.uuid4().hex
            state = {
                "id": identity,
                "model": name,
                "library": str(models_dir()),
                "status": "queued",
                "stage": "waiting",
                "started_at": time.time(),
                "updated_at": time.time(),
                "pid": None,
                "bytes_done": 0,
                "bytes_total": 0,
                "transfer_bytes_done": 0,
                "files_done": 0,
                "files_total": 0,
                "message": "等待模型準備",
                "error": None,
            }
            if name == models.S2TT_MODEL and s2tt_pack is not None:
                state["s2tt_pack"] = s2tt_pack
            if name == S2TT_MODEL and models.DEFAULT_ASR in requested and s2tt_pack is None:
                state["wait_for_haas"] = True
            atomic_json(path, state)
            env = dict(
                os.environ,
                ONSEI_ROOT=str(ROOT),
                PYTHONPATH=str(ROOT / "src"),
                HF_XET_CACHE=str(download_cache() / "xet"),
            )
            try:
                with (directory / (identity + ".log")).open("w", encoding="utf-8") as log:
                    print(f"Starting model worker: {name} ({identity})", file=log, flush=True)
                    process = subprocess.Popen(
                        [sys.executable, "-s", "-u", "-X", "utf8", "-m",
                         "onsei.modelmanager", "worker", name, identity],
                        cwd=ROOT,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        **spawn_options(),
                    )
            except OSError as error:
                state.update(status="failed", message="模型準備失敗", error=str(error))
                atomic_json(path, state)
            else:
                # Publish under the submit lock, before the child can claim the job.
                state.update(pid=process.pid, process_identity=process_identity(process.pid))
                atomic_json(path, state)
                threading.Thread(target=_watch_worker, args=(process, path, identity), daemon=True).start()
            states.append(state)
    return states


def _watch_worker(process, path, identity):
    code = process.wait()
    with FileLock(path.parent.parent / "model-submit.lock"):
        try:
            state = json.loads(path.read_bytes())
        except FileNotFoundError:
            return
        if state["id"] != identity or state["status"] not in ACTIVE | {"interrupted"}:
            return
        if (path.parent / (identity + ".cancel")).exists():
            return
        error = f"模型準備程序提前結束（結束碼 {code}），請查看詳細紀錄。"
        state.update(status="failed", message="模型準備失敗", error=error, updated_at=time.time())
        atomic_json(path, state)
        with (path.parent / (identity + ".log")).open("a", encoding="utf-8") as log:
            print(f"Model worker exited before saving its result (exit code {code}).", file=log)


def job_log(name):
    file = log_path(name)
    if file is None:
        return ""
    with file.open("rb") as stream:
        stream.seek(max(0, file.stat().st_size - 200000))
        text = stream.read().decode("utf-8", errors="replace")
        return re.sub("\\x1b\\[[0-?]*[ -/]*[@-~]", "", text).replace("\r", "\n")


def log_path(name):
    state = read_job(name)
    if not state:
        return None
    if not re.fullmatch("[a-f0-9]{32}", state["id"]):
        raise ValueError("Invalid model job ID")
    file = paths(name)[0] / (state["id"] + ".log")
    if not file.exists():
        return None
    return file


def cancel_download(name):
    with FileLock(STATE / "model-submit.lock"):
        path = paths(name)[1]
        state = json.loads(path.read_text())
        if state["status"] not in ACTIVE:
            return state
        if state["status"] == "queued":
            # The child rechecks the durable state under the same lock on startup.
            (path.parent / (state["id"] + ".cancel")).touch()
        elif state.get("pid") and alive(state):
            if not process_owned(state, ["onsei.modelmanager", "worker", name, state["id"]], ROOT):
                raise ConflictError("無法確認下載程序身分")
            (path.parent / (state["id"] + ".cancel")).touch()
            signal_group(state["pid"], signal.SIGTERM)
        elif not state.get("pid"):
            (path.parent / (state["id"] + ".cancel")).touch()
        state.update(status="cancelled", message="已取消；保留可續傳的檔案", updated_at=time.time())
        atomic_json(path, state)
        return state


def tasks_pending():
    index = workspace_dir(ROOT) / "index.db"
    if not index.exists():
        return False
    with closing(sqlite3.connect(index)) as db:
        for identity, saved in db.execute("SELECT id,path FROM projects"):
            try:
                path = project_location(index.parent, identity, saved)
            except ValueError:
                continue
            if (path / "project.db").exists() and Store(path).has_active_jobs():
                return True
    return False


def delete_model(name):
    paths(name)
    try:
        with (
            FileLock(locks_dir() / "model-operation.lock", timeout=0),
            FileLock(STATE / "model-submit.lock"),
            FileLock(gpu_lock_path(locks_dir()), timeout=0),
        ):
            job = json.loads(paths(name)[1].read_text()) if paths(name)[1].exists() else None
            if (job and live_download(job)) or tasks_pending():
                raise ConflictError("已有待處理或執行中任務，請完成後再刪除模型")
            removed = -shared_model_bytes(name)
            targets = (
                models.model_dir(name),
                models_dir() / ".sources" / name,
                download_cache() / "downloads" / name,
            )
            for path in targets:
                if path.is_symlink():
                    raise ValueError("模型目錄是符號連結，拒絕刪除")
            for path in targets:
                if path.exists():
                    removed += bytes_on_disk(path)
                    shutil.rmtree(path)
            if job:
                job.update(
                    status="deleted",
                    stage="deleted",
                    message="模型已刪除，可重新下載",
                    error=None,
                    updated_at=time.time(),
                )
                atomic_json(paths(name)[1], job)
            return {"model": name, "removed_bytes": removed}
    except Timeout as error:
        raise ConflictError("模型正在下載或供 GPU 任務使用，請完成後再刪除") from error


def worker(name, identity):
    import traceback

    path = paths(name)[1]
    guard = threading.RLock()
    with FileLock(STATE / "model-submit.lock"):
        state = json.loads(path.read_text())
        if state["id"] != identity or state["status"] != "queued":
            return
        state.update(status="running", pid=os.getpid(), process_identity=process_identity(os.getpid()))
        atomic_json(path, state)
    last_write = 0.0
    print(
        json.dumps(
            {"model": name, "revision": models.REGISTRY[name][1], "job": identity}, ensure_ascii=False
        ),
        flush=True,
    )

    def progress(update):
        nonlocal last_write
        with guard:
            if (path.parent / (identity + ".cancel")).exists():
                return
            changed = state["stage"] != update.get("stage", state["stage"])
            if changed:
                print(json.dumps(update, ensure_ascii=False), flush=True)
                state.update(bytes_done=0, bytes_total=0, transfer_bytes_done=0, files_done=0, files_total=0)
            state.update(update, updated_at=time.time())
            if changed or time.monotonic() - last_write > 0.2:
                # Readers and cancellation use this same lock. Windows can
                # reject an open racing with the atomic replacement.
                with FileLock(STATE / "model-submit.lock"):
                    current = json.loads(path.read_text())
                    if current["id"] == identity and current["status"] == "running":
                        atomic_json(path, state)
                        last_write = time.monotonic()

    try:
        options = {"s2tt_pack": state["s2tt_pack"]} if "s2tt_pack" in state else {}
        if state.get("wait_for_haas"):
            # Both jobs were queued under the submit lock. Let Haas finish before
            # the S2TT installer decides whether it needs a separate encoder.
            progress({"stage": "waiting", "message": "等待 Haas JA F16 以共用語音編碼器"})
            while (haas_job := read_job(models.DEFAULT_ASR)) and haas_job["status"] in ACTIVE:
                time.sleep(0.5)
        models.prepare(name, progress, **options)
        if not installed(name):
            raise ValueError("模型檔案不完整，請重試或查看詳細紀錄")
        state.update(status="completed", stage="completed", message="模型準備完成")
    except Exception as error:
        traceback.print_exc()
        state.update(status="failed", error=models.preparation_error(error), message="模型準備失敗")
    finally:
        with guard, FileLock(STATE / "model-submit.lock"):
            current = json.loads(path.read_text())
            if (
                current["id"] == identity
                and current["status"] != "cancelled"
                and (not (path.parent / (identity + ".cancel")).exists())
            ):
                state["updated_at"] = time.time()
                atomic_json(path, state)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "worker":
        raise SystemExit("Use Ownsei model management to launch preparation")
    worker(sys.argv[2], sys.argv[3])
