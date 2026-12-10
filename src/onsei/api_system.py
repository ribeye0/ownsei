"""System and model-management HTTP routes, independent of project storage."""

import json
from uuid import uuid4
from typing import ClassVar, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from filelock import FileLock
from pydantic import BaseModel, JsonValue

from onsei.user_paths import config_dir
from onsei.util import atomic_json

router = APIRouter(tags=["system"])


@router.get("/api/system")
def system_status():
    from onsei.environment import inspect_environment

    return inspect_environment()


@router.get("/api/devices")
def execution_devices():
    from onsei.backend import inventory

    return inventory()


@router.get("/api/models")
def model_catalog():
    from onsei.modelmanager import catalog

    return catalog()


class LibraryChange(BaseModel):
    path: str
    mode: Literal["select", "move"]
    expected_source: str


@router.post("/api/models/library")
def model_library(body: LibraryChange):
    from onsei.model_library import change_library

    try:
        return change_library(body.path, body.mode, body.expected_source)
    except OSError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/api/models/library/open")
def model_library_open():
    from onsei.model_library import open_library

    try:
        return open_library()
    except OSError as error:
        raise HTTPException(422, str(error)) from error


class ModelDownloads(BaseModel):
    models: list[str]
    s2tt_pack: str | None = None


@router.post("/api/models/download")
def model_download(body: ModelDownloads):
    from onsei.modelmanager import start_download
    from onsei.diskspace import InsufficientSpace

    try:
        if body.s2tt_pack is not None:
            return start_download(body.models, s2tt_pack=body.s2tt_pack)
        return start_download(body.models)
    except InsufficientSpace as error:
        raise HTTPException(507, str(error)) from error


@router.get("/api/models/{name}/log")
def model_download_log(name: str):
    from onsei.modelmanager import job_log

    return {"text": job_log(name)}


@router.get("/api/models/{name}/log/download")
def model_full_log(name: str):
    from onsei.modelmanager import log_path

    path = log_path(name)
    if path is None:
        raise HTTPException(404, "模型紀錄不存在")
    return FileResponse(path, filename=f"{name}-{path.stem[:8]}.log", media_type="text/plain")


@router.post("/api/models/{name}/cancel")
def model_download_cancel(name: str):
    from onsei.modelmanager import cancel_download

    return cancel_download(name)


@router.delete("/api/models/{name}")
def model_delete(name: str):
    from onsei.modelmanager import delete_model

    return delete_model(name)


class InterfacePreferences(BaseModel):
    keys: ClassVar[set[str]] = {
        "locale",
        "theme",
        "export",
        "execution",
        "vad",
        "asr_filter",
        "follow_playback",
        "playback_rate",
    }
    values: dict[str, JsonValue]
    import_missing: bool = False


def read_interface_file(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


@router.post("/api/preferences/interface/recover")
def recover_interface_preferences():
    path = config_dir() / "interface.json"
    with FileLock(str(path) + ".lock", timeout=5):
        try:
            read_interface_file(path)
        except ValueError:
            # Only move a still-invalid file. Another window may have repaired it.
            path.rename(path.with_name(f"interface.invalid-{uuid4().hex}.json"))
            return {"recovered": True}
    return {"recovered": False}


@router.post("/api/preferences/interface")
def interface_preferences(body: InterfacePreferences):
    if body.values.keys() - body.keys or len(json.dumps(body.values)) > 16384:
        raise ValueError("無效的介面設定")
    path = config_dir() / "interface.json"
    with FileLock(str(path) + ".lock", timeout=5):
        try:
            current = read_interface_file(path)
        except ValueError as error:
            raise HTTPException(409, {"code": "invalid_interface_preferences", "path": str(path)}) from error
        merged = {**body.values, **current} if body.import_missing else {**current, **body.values}
        if merged != current:
            atomic_json(path, merged)
        return merged
