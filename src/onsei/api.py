from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from filelock import Timeout as LockTimeout
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from onsei import project_registry as workspace
from onsei.api_jobs import JobRequest as JobRequest
from onsei.api_jobs import TranslationOptionsRequest as TranslationOptionsRequest
from onsei.api_jobs import router as jobs_router
from onsei.api_media import router as media_router
from onsei.api_projects import CreateProject as CreateProject
from onsei.api_projects import create_project as create_project
from onsei.api_projects import projects as projects
from onsei.api_projects import restore_project as restore_project
from onsei.api_projects import router as projects_router
from onsei.api_results import router as results_router
from onsei.api_system import router as system_router
from onsei.global_preferences import load_global, save_global
from onsei.importjobs import latest_import
from onsei.models import DEFAULT_ASR, DEFAULT_TRANSLATION
from onsei.preferences import (
    DEFAULT_STYLES,
)
from onsei.project_paths import project_location
from onsei.project_registry import project as project
from onsei.project_registry import registered_project as registered_project
from onsei.project_registry import registry as registry
from onsei.runner import recover
from onsei.storage import ConflictError, Store
from onsei.terminology import normalize_entries
from onsei.updater import updates
from onsei.util import ROOT

app = FastAPI(title="Ownsei", docs_url="/api/docs", redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"], www_redirect=False)


app.include_router(system_router)


@app.middleware("http")
async def local_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and origin != f"http://{request.headers.get('host')}":
        return JSONResponse({"detail": "Local same-origin access required"}, status_code=403)
    try:
        return await admit_update(request, call_next)
    except ConflictError as e:
        return JSONResponse({"detail": str(e)}, status_code=409)
    except (sqlite3.OperationalError, LockTimeout) as e:
        return JSONResponse(
            {"detail": f"資料或檔案正在被其他操作使用，請稍後重新載入確認：{e}"}, status_code=503
        )
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=422)


# Admission and counting run on the event loop, before a request enters a worker thread.
# Downloads leave ordinary requests alone. Only the explicit restart drains writes.
async def admit_update(request: Request, call_next):
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return await call_next(request)
    state = request.app.state
    install = request.url.path == "/api/update/install"
    if getattr(state, "update_drain", False) or (install and getattr(state, "writers", 0)):
        return JSONResponse({"detail": "仍有操作進行中，請稍後再試"}, status_code=409)
    state.writers = getattr(state, "writers", 0) + 1
    if install:
        state.update_drain = True
    try:
        return await call_next(request)
    finally:
        state.writers -= 1
        if install:
            state.update_drain = updates.status()["phase"] == "installing"


@app.get("/api/update")
def update_status():
    return updates.status()


@app.post("/api/update/check")
def check_update():
    return updates.begin("check")


@app.post("/api/update/download")
def download_update():
    return updates.begin("download")


@app.post("/api/update/install")
def install_update(background: BackgroundTasks):
    if getattr(app.state, "unsaved_edits", lambda: False)():
        raise HTTPException(409, "安裝前請先儲存或放棄字幕草稿。")
    if updates.status()["phase"] != "ready":
        raise HTTPException(409, "尚無可安裝的更新")
    if reason := active_work():
        raise HTTPException(409, reason)
    status = updates.install()
    if callback := getattr(app.state, "exit_after_install", None):
        background.add_task(callback)
    return status


def active_work() -> str | None:
    from onsei import modelmanager

    with workspace.registry() as db:
        for identity, saved in db.execute("SELECT id,path FROM projects"):
            try:
                path = project_location(workspace.REGISTRY.parent, identity, saved)
            except ValueError:
                continue  # External project registered on another operating system.
            if not (path / "project.db").is_file():
                continue
            store = Store(path)
            recover(store)
            if store.has_active_jobs() or (latest_import(store) or {}).get("status") == "running":
                return "仍有處理或匯入任務，請在完成後再安裝"
    for name in modelmanager.models.REGISTRY:
        if (modelmanager.read_job(name) or {}).get("status") in modelmanager.ACTIVE:
            return "仍有模型正在下載，請在完成後再安裝"
    return None


@app.get("/api/preferences/defaults")
def preference_defaults():
    from onsei.translation_policy import DEFAULT_GLOSSARY

    return {
        "asr": DEFAULT_ASR,
        "translation": DEFAULT_TRANSLATION,
        "translation_style": DEFAULT_STYLES["zh-Hant"],
        "translation_styles": DEFAULT_STYLES,
        "target_language": "zh-Hant",
        "glossary_entries": normalize_entries(DEFAULT_GLOSSARY),
    }


@app.get("/api/preferences/global")
def global_preferences():
    return load_global()


class GlobalPreferencesRequest(BaseModel):
    revision: int = Field(ge=0, strict=True)
    glossary_entries: list[dict] | dict
    glossary_entries_en: list[dict] | dict | None = None


@app.put("/api/preferences/global")
def update_global_preferences(body: GlobalPreferencesRequest):
    return save_global(body.glossary_entries, body.revision, english=body.glossary_entries_en)


class NativePickerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["file", "directory", "model"]
    initial: str = Field(default="", max_length=4096)
    locale: Literal["en", "zh-Hant", "zh-Hans"] | None = None


@app.post("/api/native-picker")
def native_picker(body: NativePickerRequest):
    from onsei.native_picker import choose_path

    try:
        picker = getattr(app.state, "native_picker", choose_path)
        return {"path": picker(body.kind, body.initial, body.locale)}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/local-files")
def local_files(path: str | None = None):
    from onsei.localfiles import browse_audio

    try:
        return browse_audio(path)
    except OSError as error:
        raise HTTPException(422, f"無法讀取目錄：{error}") from error


app.include_router(projects_router)
app.include_router(jobs_router)
app.include_router(results_router)
app.include_router(media_router)


static = ROOT / "frontend/dist"


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
def frontend_entry():
    # Reproducible release archives can give successive HTML shells the same
    # timestamp and size. Always serve the shell naming this build's assets.
    index = static / "index.html"
    if index.is_file():
        return FileResponse(index, headers={"Cache-Control": "no-store"})
    return {"message": "Build the frontend: cd frontend && npm ci && npm run build"}


if static.exists():
    app.mount("/", StaticFiles(directory=static, html=True), name="ui")
