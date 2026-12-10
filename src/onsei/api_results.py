"""Transcript versions, translation selection and subtitle editing."""

from __future__ import annotations

from contextlib import contextmanager

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from onsei import project_registry as workspace
from onsei.runner import recover
from onsei.view import public_cue, track_view

router = APIRouter()


@router.get("/api/projects/{p}/tracks/{t}/cues")
def cues(p: str, t: str):
    return [public_cue(c) for c in workspace.project(p).cues(t)]


@router.get("/api/projects/{p}/tracks/{t}/view")
def result_view(p: str, t: str, compact: bool = False):
    return track_view(workspace.project(p), t, compact=compact)


class EditRequest(BaseModel):
    revision: int
    changes: dict
    translation_version: str | None = None


@router.get("/api/projects/{p}/cues/{c}/diagnostics")
def cue_diagnostics(p: str, c: str, revision: int, translation: str | None = None):
    cue = workspace.project(p).cue(c)
    if cue.revision != revision or cue.provenance.get("translation_version") != translation:
        raise HTTPException(409, "字幕版本已變更，請重新開啟問題回報")
    return cue.provenance


@router.patch("/api/projects/{p}/cues/{c}")
def edit(p: str, c: str, body: EditRequest):
    s = workspace.project(p)
    # Legacy clients omit result ID; their revision still protects translation switches.
    expected = (
        body.translation_version
        if "translation_version" in body.model_fields_set
        else s.cue(c).provenance.get("translation_version")
    )
    changes = dict(body.changes)
    if "translated_override" in changes:
        translated = changes.pop("translated_override")
        if "zh_override" in changes and changes["zh_override"] != translated:
            raise HTTPException(422, "Conflicting translation overrides")
        changes["zh_override"] = translated
    result = s.edit(c, changes, body.revision, require_active=True, expected_result=expected)
    return public_cue(result)


@router.get("/api/projects/{p}/tracks/{t}/versions")
def versions(p: str, t: str):
    return workspace.project(p).transcript_versions(t)


@router.post("/api/projects/{p}/tracks/{t}/versions/{v}")
def activate(p: str, t: str, v: str, compact: bool = False):
    with idle_project(p) as s:
        try:
            s.activate_transcript(t, v)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        view = track_view(s, t, compact=compact)
    return {"ok": True, **view}


@contextmanager
def idle_project(p):
    # Same registry transaction as submissions: a deletion/switch cannot race
    # with a queued worker deciding which transcript or result to process.
    with workspace.registry() as db:
        db.execute("BEGIN IMMEDIATE")
        s = workspace.registered_project(db, p)
        recover(s)
        active = s.has_active_jobs()
        if active:
            raise HTTPException(409, "請先取消或等待專案的任務完成，再切換或刪除版本。")
        yield s


@router.delete("/api/projects/{p}/tracks/{t}/versions/{v}")
def delete_transcript(p: str, t: str, v: str):
    with idle_project(p) as s:
        s.delete_transcript(t, v)
    return {"ok": True}


@router.get("/api/projects/{p}/tracks/{t}/translations")
def translation_versions(p: str, t: str, version: str | None = None):
    return workspace.project(p).translation_versions(t, version)


@router.post("/api/projects/{p}/tracks/{t}/translations/{v}")
def activate_translation(p: str, t: str, v: str, compact: bool = False):
    with idle_project(p) as s:
        s.activate_translation(t, v)
        view = track_view(s, t, compact=compact)
    return {"ok": True, **view}


@router.delete("/api/projects/{p}/tracks/{t}/translations/{v}")
def delete_translation(p: str, t: str, v: str):
    with idle_project(p) as s:
        s.delete_translation(t, v)
    return {"ok": True}
