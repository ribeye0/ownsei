"""Job submission, recovery, progress and logs."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from filelock import FileLock
from pydantic import BaseModel, BeforeValidator, ConfigDict

from onsei import project_registry as workspace
from onsei.context import drop_retired_format
from onsei.joblogs import read_log, stream_log
from onsei.models import ASR_MODELS, DEFAULT_ASR, DEFAULT_TRANSLATION, TRANSLATION_MODELS
from onsei.preferences import (
    pin_translation_settings,
    translation_preferences,
    updated_preferences,
)
from onsei.runner import cancel_job, recover, resume_job, start_job
from onsei.storage import Store

router = APIRouter()


@router.get("/api/projects/{p}/jobs")
def jobs_view(p: str):
    return job_snapshot(workspace.project(p))


def job_snapshot(s: Store):
    recover(s)
    jobs = {j["id"]: j for j in s.jobs()}
    jobs.update({j["id"]: j for j in s.active_jobs()})
    with FileLock(s.path / "logs/heartbeat.lock"):
        for job in jobs.values():
            heartbeat = s.path / "logs" / f"{job['id']}.heartbeat.json"
            try:
                value = json.loads(heartbeat.read_text(encoding="utf-8"))
                if value.get("identity") == job.get("process_identity"):
                    job["heartbeat_age_seconds"] = max(0, time.time() - value["time"])
            except (FileNotFoundError, ValueError, KeyError):
                pass
    result = []
    for job in sorted(jobs.values(), key=lambda j: j["created_at"], reverse=True):
        options = dict(job.get("options", {}))
        snapshots = options.pop("input_snapshots", {})
        options["input_fingerprints"] = {
            track: {k: snapshot.get(k) for k in ("version", "result_id", "source_key", "translation_key")}
            for track, snapshot in snapshots.items()
        }
        result.append({**job, "options": options})
    return result


class TranslationOptionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    context: Literal[8192, 16384, 32768, 65536, 98304, 131072, 262144] | None = None
    names: bool | None = None
    history: bool | None = None
    qformer: Literal["hant-a", "hant-600", "hant-v2-350", "hans-300", "hans-v2-579"] | None = None


class JobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = "run"
    asr: str = DEFAULT_ASR
    translation: str = DEFAULT_TRANSLATION
    track_ids: list[str] | None = None
    cue_ids: list[str] | None = None
    target_language: str | None = None
    translation_style: str | None = None
    continue_on_error: bool = False
    fresh_asr: bool = False
    translation_options: Annotated[TranslationOptionsRequest | None, BeforeValidator(drop_retired_format)] = (
        None
    )
    transcript_versions: dict[str, str] | None = None
    asr_filter: dict | None = None
    execution: dict | None = None


@router.post("/api/projects/{p}/jobs")
def new_job(p: str, body: JobRequest):
    if body.action not in ("run", "transcribe", "translate", "speech_translate", "export"):
        raise HTTPException(422, "Unknown action")
    if (
        body.action in ("run", "transcribe") and body.asr not in ASR_MODELS
    ) or body.translation not in TRANSLATION_MODELS:
        raise HTTPException(422, "Unknown model")
    options = body.model_dump(exclude={"action"})
    if body.action == "speech_translate" and "translation" not in body.model_fields_set:
        options.pop("translation")
    from onsei.backend import normalize_execution

    try:
        options["execution"] = normalize_execution(body.execution)
    except ValueError as error:
        raise HTTPException(422, str(error))
    if body.asr_filter is not None:
        from onsei.asr_filter import normalize_filter

        try:
            normalized = normalize_filter(body.asr_filter)
        except ValueError as error:
            raise HTTPException(422, str(error))
        options["asr_filter"] = {k: v for k, v in normalized.items() if k != "pipeline"}
    if body.translation_options is not None:
        options["translation_options"] = body.translation_options.model_dump(exclude_none=True)
    with workspace.registry() as db:
        db.execute("BEGIN IMMEDIATE")
        s = workspace.registered_project(db, p)
        if body.track_ids == []:
            raise HTTPException(422, "請至少選擇一條音軌")
        track_versions = {t.id: t.active_version for t in s.tracks()}
        if options["track_ids"] and set(options["track_ids"]).difference(track_versions):
            raise HTTPException(422, "Unknown track")
        selected_tracks = body.track_ids or list(track_versions)
        if not selected_tracks:
            raise HTTPException(422, "專案沒有可處理的音軌")
        overrides = {
            k: options.pop(k) for k in ("target_language", "translation_style") if options.get(k) is not None
        }
        options.pop("target_language", None)
        options.pop("translation_style", None)
        settings = s.settings()
        options["translation_settings"] = (
            pin_translation_settings(
                {**settings, **updated_preferences(settings, overrides)},
            )
            if body.action in ("run", "translate", "speech_translate")
            else translation_preferences(settings)
        )
        if body.transcript_versions is None:
            options.pop("transcript_versions", None)
            if body.action == "translate" and any(
                not s.has_cues(t, track_versions[t]) for t in selected_tracks
            ):
                raise HTTPException(422, "所選音軌尚無逐字稿，請先轉錄")
        else:
            if body.action != "translate" or set(body.transcript_versions) != set(selected_tracks):
                raise HTTPException(422, "翻譯來源須對應全部所選音軌")
            for track_id, version in body.transcript_versions.items():
                if not s.has_cues(track_id, version):
                    raise HTTPException(422, "所選轉錄不存在，請重新選擇來源")
        job = s.new_job(body.action, options)
        start_job(s, job["id"])
    return s.job(job["id"])


@router.post("/api/projects/{p}/jobs/{j}/cancel")
def cancel(p: str, j: str):
    cancel_job(workspace.project(p), j)
    return {"ok": True}


@router.post("/api/projects/{p}/jobs/{j}/resume")
def resume(p: str, j: str):
    with workspace.registry() as db:
        db.execute("BEGIN IMMEDIATE")
        s = workspace.registered_project(db, p)
        old = s.job(j)
        if old["status"] in ("queued", "running", "waiting", "cancelling"):
            raise HTTPException(409, "Job already active")
        job = resume_job(s, old)
        start_job(s, job["id"])
    return s.job(job["id"])


@router.get("/api/projects/{p}/events")
async def events(p: str, request: Request):
    s = await asyncio.to_thread(workspace.project, p)

    def read_events():
        return json.dumps(s.jobs(), ensure_ascii=False)

    async def stream():
        previous = None
        while not await request.is_disconnected():
            data = await asyncio.to_thread(read_events)
            if data != previous:
                yield f"data: {data}\n\n"
                previous = data
            else:
                yield ": keepalive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/api/projects/{p}/jobs/{j}/log")
def job_log(p: str, j: str):
    s = workspace.project(p)
    try:
        job = s.job(j)
    except ValueError as e:
        raise HTTPException(404, "Unknown job") from e
    return {"text": read_log(s, job), "status": job["status"], "updated_at": job["updated_at"]}


@router.get("/api/projects/{p}/jobs/{j}/log/download")
def download_job_log(p: str, j: str):
    s = workspace.project(p)
    try:
        job = s.job(j)
    except ValueError as e:
        raise HTTPException(404, "Unknown job") from e
    return StreamingResponse(
        stream_log(s, job),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="onsei-job-{job["id"]}.log"',
            "Cache-Control": "no-store",
        },
    )
