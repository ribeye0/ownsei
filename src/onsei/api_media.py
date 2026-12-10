"""Audio playback and subtitle exports."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from onsei import project_registry as workspace
from onsei.export import export_track
from onsei.snapshots import fresh_exports

router = APIRouter()


@router.get("/api/projects/{p}/tracks/{t}/audio")
@router.head("/api/projects/{p}/tracks/{t}/audio")
def playback(p: str, t: str):
    s = workspace.project(p)
    track = s.track(t)
    source = Path(track.source)
    if not source.is_file():
        raise HTTPException(404, "原音檔不存在，請檢查是否已移動或刪除。")
    from onsei.audio import playback_source

    audio = playback_source(s, track)
    return FileResponse(audio, media_type="audio/mpeg" if audio.suffix == ".mp3" else None)


@router.get("/api/projects/{p}/exports")
def exports(p: str):
    return fresh_exports(workspace.project(p))


@router.get("/api/projects/{p}/exports/{filename}")
def download(p: str, filename: str):
    s = workspace.project(p)
    directory = s.path / "exports"
    target = (directory / filename).resolve()
    if not target.is_file():
        raise HTTPException(404, "Export does not exist")
    if filename not in fresh_exports(s):
        raise HTTPException(409, "Export is stale; generate it again")
    if target.parent != directory.resolve() or not target.is_file():
        raise HTTPException(404, "Export does not exist")
    # Legacy auto-export storage names include version IDs. They remain private
    # identifiers; downloaded attachments use the original audio basename too.
    from onsei.delivery import audio_stem
    from onsei.snapshots import result_exports

    download_name = target.name
    with s.db() as db:
        db.execute("BEGIN")
        for track in s.tracks():
            _, cues = s.read_result(db, track.id)
            if filename in result_exports(db, track.id, cues):
                extension = ".timed.md" if filename.endswith("bilingual-timed.md") else target.suffix
                download_name = audio_stem(track) + extension
                break
    return FileResponse(target, filename=download_name)


@router.post("/api/projects/{p}/export")
def export(p: str, body: dict):
    s = workspace.project(p)
    tracks = body.get("track_ids") or [t.id for t in s.tracks()]
    return [
        f.name
        for t in tracks
        for f in export_track(s, t, s.path / "exports", body.get("japanese_only", False))
    ]


class DeliverySelection(BaseModel):
    track_id: str
    version: str | None = None
    result_id: str | None = None


class DeliveryRequest(BaseModel):
    selections: list[DeliverySelection]
    languages: list[str] = ["bilingual"]
    formats: list[str] = ["vtt"]
    chinese: str = "as-result"
    language_tag: bool = False
    destination: str = "download"
    overwrite: bool = False
    clear_cache: bool = False


@router.post("/api/projects/{p}/deliveries")
def delivery(p: str, body: DeliveryRequest):
    from onsei.delivery import prepare_delivery

    return prepare_delivery(
        workspace.project(p),
        [v.model_dump() for v in body.selections],
        body.languages,
        body.formats,
        body.chinese,
        language_tag=body.language_tag,
        destination=body.destination,
        overwrite=body.overwrite,
        clear_cache=body.clear_cache,
    )


@router.post("/api/projects/{p}/deliveries/{identity}/clear-cache")
def clear_delivery_cache(p: str, identity: str):
    from onsei.delivery import cleanup_delivery_pcm

    try:
        return cleanup_delivery_pcm(workspace.project(p), identity)
    except FileNotFoundError:
        raise HTTPException(404, "找不到匯出紀錄") from None


@router.get("/api/projects/{p}/deliveries/{identity}")
def download_delivery(p: str, identity: str):
    from onsei.delivery import delivery_download

    try:
        path, filename = delivery_download(workspace.project(p), identity)
    except FileNotFoundError as error:
        raise HTTPException(404, "匯出下載不存在") from error
    return FileResponse(path, media_type="application/zip", filename=filename)


@router.get("/api/projects/{p}/deliveries/{identity}/files/{index}")
def download_delivery_file(p: str, identity: str, index: int):
    from onsei.delivery import delivery_file

    try:
        path, filename = delivery_file(workspace.project(p), identity, index)
    except FileNotFoundError as error:
        raise HTTPException(404, "匯出下載不存在") from error
    return FileResponse(path, filename=filename)
