"""Project lifecycle, settings, audio imports and issue locations."""

from __future__ import annotations

import sqlite3
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException
from filelock import Timeout as LockTimeout
from pydantic import BaseModel, Field, field_validator

from onsei import project_registry as workspace
from onsei.api_jobs import job_snapshot
from onsei.audio import import_audio
from onsei.importjobs import latest_import, read_import, start_import
from onsei.preferences import (
    translation_preferences,
    updated_preferences,
)
from onsei.project_paths import project_location
from onsei.runner import recover
from onsei.storage import Store
from onsei.terminology import enabled_terms, normalize_entries

router = APIRouter()


class CreateProject(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    path: str | None = None
    copy_from: str | None = None
    target_language: str = "zh-Hant"

    @field_validator("target_language")
    @classmethod
    def valid_target(cls, value):
        translation_preferences({"target_language": value})
        return value

    @field_validator("title")
    @classmethod
    def nonempty_title(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("專案標題不可空白")
        return value


@router.get("/api/projects")
def projects(trashed: bool = False):
    result = []
    with workspace.registry() as db:
        rows = db.execute(
            "SELECT id,path,trashed_at FROM projects WHERE (trashed_at IS NOT NULL)=? ORDER BY rowid",
            (trashed,),
        ).fetchall()
    for identity, path, trashed_at in rows:
        try:
            s = Store(project_location(workspace.REGISTRY.parent, identity, path))
            recover(s)
            result.append(
                {
                    "id": identity,
                    "path": str(s.path),
                    **s.settings(),
                    "tracks": s.track_count(),
                    "trashed_at": trashed_at,
                }
            )
        except ValueError:
            pass
    return result


@router.post("/api/projects")
def create_project(body: CreateProject):
    identity = uuid.uuid4().hex[:12]
    if body.path and body.copy_from:
        raise ValueError("不能同時指定既有目錄與複製來源")
    path = Path(body.path).resolve() if body.path else workspace.REGISTRY.parent / identity
    existing_data = (path / "project.db").exists()
    if body.copy_from:
        from onsei.project_copy import copy_project

        s = copy_project(Path(body.copy_from), path)
    else:
        s = Store(path) if existing_data else Store.create(path, body.title)
        if not existing_data:
            s.update_settings(updated_preferences(s.settings(), {"target_language": body.target_language}))
    with workspace.registry() as db:
        relative_key = s.path.name if s.path.parent == workspace.REGISTRY.parent else None
        existing = db.execute(
            "SELECT id,trashed_at FROM projects WHERE path IN (?,?)", (str(s.path), relative_key)
        ).fetchone()
        if existing:
            if existing[1] is not None:
                raise HTTPException(409, "這個專案已在垃圾桶，請使用還原功能。")
            return {"id": existing[0]}
        db.execute(
            "INSERT INTO projects(id,path) VALUES (?,?)", (identity, str(s.path) if body.path else identity)
        )
    return {"id": identity}


@router.delete("/api/projects/{p}")
def trash_project(p: str):
    with workspace.registry() as db:
        # Serialize with job submission so a queued/running task cannot be orphaned.
        db.execute("BEGIN IMMEDIATE")
        s = workspace.registered_project(db, p, include_trash=True)
        recover(s)
        active = s.has_active_jobs()
        importing = latest_import(s)
        if importing and importing["status"] == "running":
            raise HTTPException(409, "專案仍在匯入音檔，請等待完成再刪除。")
        if active:
            raise HTTPException(409, "專案仍有排隊或執行中的任務，請先取消或等待完成再刪除。")
        db.execute("UPDATE projects SET trashed_at=COALESCE(trashed_at,?) WHERE id=?", (time.time(), p))
    return {"ok": True}


@router.post("/api/projects/{p}/restore")
def restore_project(p: str):
    with workspace.registry() as db:
        db.execute("BEGIN IMMEDIATE")
        workspace.registered_project(db, p, include_trash=True)
        db.execute("UPDATE projects SET trashed_at=NULL WHERE id=?", (p,))
    return {"ok": True}


@router.get("/api/projects/{p}/purge")
def purge_scope(p: str):
    from onsei.localfiles import removal_scope

    with workspace.registry() as db:
        s = workspace.registered_project(db, p, include_trash=True)
        scope = removal_scope(s, p, workspace.REGISTRY.parent)
    return {"scope": scope, "path": str(s.path)}


@router.delete("/api/projects/{p}/purge")
def purge_project(p: str):
    from onsei.localfiles import removal_scope, remove_workspace

    with workspace.registry() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT trashed_at FROM projects WHERE id=?", (p,)).fetchone()
        if not row or row[0] is None:
            raise HTTPException(409, "只能永久刪除垃圾桶內的專案")
        s = workspace.registered_project(db, p, include_trash=True)
        recover(s)
        importing = latest_import(s)
        if s.has_active_jobs() or (importing and importing["status"] == "running"):
            raise HTTPException(409, "專案仍有活動任務，請等待或取消後再刪除")
        scope = removal_scope(s, p, workspace.REGISTRY.parent)
        if scope == "workspace":
            try:
                remove_workspace(s)
            except OSError as error:
                raise HTTPException(503, f"工作資料清除未完成，請檢查檔案權限後重試：{error}") from error
        db.execute("DELETE FROM projects WHERE id=?", (p,))
    return {"ok": True, "scope": scope}


class EmptyTrashRequest(BaseModel):
    project_ids: list[str] = Field(min_length=1)

    @field_validator("project_ids")
    @classmethod
    def unique_ids(cls, values):
        return list(dict.fromkeys(values))


@router.delete("/api/trash/purge")
def empty_trash(body: EmptyTrashRequest):
    # Pin the confirmation's list; projects trashed afterwards are not included.
    # Each project commits separately so one protected/failed directory does not
    # roll back registrations for workspaces already successfully removed.
    deleted, failed = [], []
    for identity in body.project_ids:
        try:
            result = purge_project(identity)
            deleted.append({"id": identity, "scope": result["scope"]})
        except HTTPException as error:
            failed.append({"id": identity, "error": str(error.detail)})
        except (ValueError, OSError, sqlite3.OperationalError, LockTimeout) as error:
            failed.append({"id": identity, "error": str(error)})
    return {"deleted": deleted, "failed": failed}


@router.get("/api/projects/{p}")
def details(p: str):
    s = workspace.project(p)
    value = s.settings()
    return {
        "settings": {
            **value,
            **updated_preferences(value, {}),
            "glossary_entries": normalize_entries(value.get("glossary_entries", value.get("glossary", {}))),
        },
        "tracks": [t.model_dump() for t in s.tracks()],
        "jobs": job_snapshot(s),
        "path": str(s.path),
    }


@router.patch("/api/projects/{p}/settings")
def settings(p: str, body: dict):
    if set(body) - {
        "title",
        "notes",
        "glossary",
        "glossary_entries",
        "glossary_entries_en",
        "translation_style",
        "translation_styles",
        "target_language",
    }:
        raise HTTPException(422, "Unsupported setting")
    if "notes" in body and not isinstance(body["notes"], str):
        raise HTTPException(422, "Notes must be a string")
    if "title" in body:
        try:
            body["title"] = CreateProject(title=body["title"]).title
        except ValueError as e:
            raise HTTPException(422, "專案標題須為 1–200 字，且不可空白。") from e
    if "glossary" in body and (
        not isinstance(body["glossary"], dict)
        or any(not isinstance(k, str) or not isinstance(v, str) for k, v in body["glossary"].items())
    ):
        raise HTTPException(422, "Glossary must map Japanese strings to Chinese strings")
    s = workspace.project(p)
    if "glossary_entries" in body or "glossary" in body:
        entries = normalize_entries(body.get("glossary_entries", body.get("glossary")))
        body.update(glossary_entries=entries, glossary=enabled_terms(entries))
    if "glossary_entries_en" in body:
        body["glossary_entries_en"] = normalize_entries(body["glossary_entries_en"], "en")
    body.update(updated_preferences(s.settings(), body))
    s.update_settings(body)
    return {"ok": True}


class ImportRequest(BaseModel):
    path: str


@router.post("/api/projects/{p}/import")
def audio_import(p: str, body: ImportRequest):
    return [t.model_dump() for t in import_audio(workspace.project(p), Path(body.path))]


@router.post("/api/projects/{p}/imports")
def begin_import(p: str, body: ImportRequest):
    with workspace.registry() as db:
        db.execute("BEGIN IMMEDIATE")
        return start_import(workspace.registered_project(db, p), Path(body.path))


@router.get("/api/projects/{p}/imports")
def import_status(p: str):
    return latest_import(workspace.project(p))


@router.get("/api/projects/{p}/imports/{identity}")
def import_progress(p: str, identity: str):
    try:
        return read_import(workspace.project(p), identity)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


class LocationRequest(BaseModel):
    project: str
    track: str
    transcript: str | None = None
    translation: str | None = None
    cue: str | None = None


@router.post("/api/locations/compact")
def compact_report(body: LocationRequest):
    from onsei.locations import compact_location

    with workspace.registry() as db:
        projects = [r[0] for r in db.execute("SELECT id FROM projects")]
        s = workspace.registered_project(db, body.project)
        return {"code": compact_location(s, body.model_dump(), projects)}


@router.get("/api/locations/resolve")
def resolve_report(code: str):
    from onsei.locations import resolve_location

    with workspace.registry() as db:
        projects = [r[0] for r in db.execute("SELECT id FROM projects")]
        return resolve_location(
            code, projects, lambda p: workspace.registered_project(db, p, include_trash=True)
        )
