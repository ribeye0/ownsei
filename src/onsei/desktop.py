"""Private desktop launcher protocol. The browser/CLI server has no desktop routes."""

import asyncio
from concurrent.futures import Future
from contextlib import suppress
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time

import h11
import psutil
import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse
from filelock import Timeout
from pydantic import BaseModel, Field

from onsei.console_text import console_language
from onsei.user_paths import config_dir, data_dir, workspace_dir, workspace_lock
from onsei.util import ROOT, atomic_json


class EditState(BaseModel):
    dirty: bool


class NavigationChange(BaseModel):
    key: str = Field(pattern=r"^(onsei:project|ownsei:project-number|onsei:track:[0-9a-f]{12})$")
    value: str | None = Field(max_length=64)


def saved_workspace():
    setting = config_dir() / "desktop.json"
    if not setting.exists():
        return data_dir() / "workspace"
    workspace = Path(json.loads(setting.read_text(encoding="utf-8"))["workspace"])
    if not workspace.is_absolute() or not (workspace / "index.db").is_file():
        raise ValueError(f"Workspace unavailable: {workspace}")
    return workspace


def session_guard(app):
    ticket = secrets.token_urlsafe(32)
    session = secrets.token_urlsafe(32)
    cookie = "ownsei_" + secrets.token_hex(8)
    path = "/_desktop/" + ticket

    @app.middleware("http")
    async def authenticate(request, call_next):
        nonlocal ticket
        if request.headers.get("origin") not in (None, f"http://{request.headers.get('host')}"):
            return JSONResponse({"detail": "Local same-origin access required"}, status_code=403)
        if ticket and request.method == "GET" and request.url.path == path:
            ticket = None
            response = RedirectResponse("/", status_code=303)
            response.set_cookie(cookie, session, httponly=True, samesite="lax")
            response.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
            return response
        if not secrets.compare_digest(request.cookies.get(cookie, "").encode(), session.encode()):
            return JSONResponse({"detail": "Desktop session required"}, status_code=403)
        if getattr(app.state, "desktop_closing", False) and request.method not in ("HEAD", "GET", "OPTIONS"):
            return JSONResponse({"detail": "Ownsei is closing"}, status_code=409)
        if request.method == "POST" and request.url.path == "/api/projects":
            started = time.monotonic()
            log = logging.getLogger("onsei.projects")
            log.info("POST /api/projects received")
            response = await call_next(request)
            log.info("POST /api/projects returned %d in %.2fs", response.status_code, time.monotonic() - started)
            return response
        return await call_next(request)

    return path


class WindowsDesktopHTTP(H11Protocol):
    """Discard late WebView reads on a closing connection without sending a second response."""

    def data_received(self, data):
        if not self.transport.is_closing() and self.conn.our_state is not h11.CLOSED:
            super().data_received(data)

    def send_400_response(self, msg):
        if self.transport.is_closing() or self.conn.our_state not in (h11.IDLE, h11.SEND_RESPONSE):
            self.transport.close()
            return
        super().send_400_response(msg)


class Controls:
    def __init__(self, output):
        self.output = output
        self.write_lock = threading.Lock()
        self.dialog_lock = threading.Lock()
        self.pending = {}

    def send(self, event, **fields):
        with self.write_lock:
            print(json.dumps({"event": event, **fields}), file=self.output, flush=True)

    def pick(self, kind, initial, locale):
        if not self.dialog_lock.acquire(blocking=False):
            raise ValueError("A native dialog is already open")
        identity = secrets.token_hex(8)
        response = self.pending[identity] = Future()
        try:
            self.send("pick", id=identity, kind=kind, initial=initial, locale=locale)
            return response.result(timeout=300)
        except TimeoutError as error:
            raise ValueError("The native dialog timed out") from error
        finally:
            self.pending.pop(identity, None)
            self.dialog_lock.release()

    def listen(self, loop, server, close_request):
        try:
            for line in sys.stdin:
                message = json.loads(line)
                if message.get("action") == "close":
                    asyncio.run_coroutine_threadsafe(close_request(), loop)
                elif message.get("action") == "picked":
                    if future := self.pending.get(message.get("id")):
                        future.set_result(message.get("path"))
        finally:
            logging.getLogger("onsei.projects").info("Desktop control pipe closed; stopping backend")
            for future in list(self.pending.values()):
                if not future.done():
                    future.set_result(None)
            loop.call_soon_threadsafe(setattr, server, "should_exit", True)


def stop_workers():
    # Only worker processes started by this backend, including their inference children.
    workers = []
    for child in psutil.Process().children():
        with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            if any(arg in ("onsei.runner", "onsei.modelmanager") for arg in child.cmdline()):
                workers.extend([*child.children(recursive=True), child])
    for process in reversed(workers):
        with suppress(psutil.NoSuchProcess):
            process.terminate()
    _, survivors = psutil.wait_procs(workers, timeout=3)
    for process in survivors:
        with suppress(psutil.NoSuchProcess):
            process.kill()
    psutil.wait_procs(survivors, timeout=2)


async def serve(controls, *, inherit_workspace=True):
    from onsei.api import active_work, app as api
    from onsei.util import STATE

    if not (ROOT / "frontend/dist/index.html").is_file():
        raise RuntimeError("Missing frontend/dist. Build the Ownsei frontend first.")
    STATE.mkdir(parents=True, exist_ok=True)
    app = FastAPI(openapi_url=None)
    api.state.native_picker = controls.pick
    path = session_guard(app)

    navigation = workspace_dir(ROOT) / ".desktop-navigation.json"
    navigation_lock = threading.Lock()

    @app.get("/api/desktop/navigation")
    def read_navigation():
        return json.loads(navigation.read_text(encoding="utf-8")) if navigation.exists() else {}

    @app.post("/api/desktop/navigation")
    def write_navigation(change: NavigationChange):
        with navigation_lock:
            values = read_navigation()
            if change.value is None:
                values.pop(change.key, None)
            else:
                values[change.key] = change.value
            atomic_json(navigation, values)
        return {"ok": True}

    @app.post("/api/desktop/workspace")
    def select_workspace():
        selected = controls.pick("directory", str(workspace_dir(ROOT)), console_language())
        if selected is None:
            return {"path": None}
        directory = Path(selected).resolve(strict=True)
        if not (directory / "index.db").is_file():
            raise HTTPException(422, "Choose the Ownsei workspace folder containing index.db")
        atomic_json(config_dir() / "desktop.json", {"workspace": str(directory)})
        return {"path": str(directory)}

    @app.post("/api/projects/{p}/deliveries/{identity}/open/{index}")
    def open_export(p: str, identity: str, index: int):
        from onsei.project_registry import project
        from onsei.delivery import delivery_metadata
        from onsei.model_library import open_directory

        try:
            _, metadata = delivery_metadata(project(p), identity)
            outputs = metadata["outputs"]
            if index < 0 or index >= len(outputs) or not outputs[index].get("written_to"):
                raise HTTPException(404, "Export directory unavailable")
            return open_directory(Path(outputs[index]["written_to"]))
        except (ValueError, OSError) as error:
            raise HTTPException(422, str(error)) from error

    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            if self.started:
                controls.send("ready", port=listener.getsockname()[1], path=path, locale=console_language())

    @app.post("/api/desktop/edit-state")
    async def edit_state(body: EditState):
        app.state.dirty = body.dirty
        return {"ok": True}

    async def close_request():
        if app.state.desktop_closing or getattr(api.state, "update_drain", False):
            return {"ok": True}
        app.state.desktop_closing = True
        try:
            busy = (bool(getattr(api.state, "writers", 0))
                    or api_module.updates.status()["phase"] == "downloading"
                    or bool(await asyncio.to_thread(active_work)))
        except Exception:
            busy = True
        if busy or app.state.dirty:
            app.state.desktop_closing = False
        controls.send("close_status", busy=busy, dirty=app.state.dirty, locale=console_language())
        return {"ok": True}

    app.state.desktop_closing = False
    app.state.dirty = False
    from onsei import api as api_module
    from onsei.desktop_update import DesktopUpdater, desktop_executable

    api_module.updates = DesktopUpdater(ROOT, desktop_executable(ROOT), inherit_workspace=inherit_workspace)
    api.state.unsaved_edits = lambda: app.state.dirty
    # The host already handles a clean close by exiting and waiting for us.
    def exit_after_install():
        app.state.desktop_closing = True
        controls.send("close_status", busy=False, dirty=False, locale=console_language())

    api.state.exit_after_install = exit_after_install
    app.mount("/", api)
    server = DesktopServer(uvicorn.Config(
        app, http=WindowsDesktopHTTP if sys.platform == "win32" else "auto",
        log_level="warning", access_log=False, timeout_graceful_shutdown=3,
    ))

    with socket.socket() as listener:
        # Prefer a stable origin for WebView preferences. Keep the chosen socket until shutdown.
        try:
            listener.bind(("127.0.0.1", 18878))
        except OSError:
            listener.bind(("127.0.0.1", 0))
        thread = threading.Thread(target=controls.listen, args=(asyncio.get_running_loop(), server, close_request), daemon=True)
        thread.start()
        await server.serve(sockets=[listener])


def main():
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("onsei.projects").setLevel(logging.INFO)
    output, sys.stdout = sys.stdout, sys.stderr
    explicit_workspace = "OWNSEI_WORKSPACE" in os.environ
    if not explicit_workspace:
        os.environ["OWNSEI_WORKSPACE"] = str(saved_workspace())
    try:
        with workspace_lock(ROOT):
            try:
                # Only sockets use asyncio here. Native control pipes and model workers
                # are managed separately. Avoid overlapped AcceptEx/read completions
                # racing a closed transport in the Windows desktop server.
                factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
                with asyncio.Runner(loop_factory=factory) as runner:
                    runner.run(serve(Controls(output), inherit_workspace=explicit_workspace))
            finally:
                stop_workers()
    except Timeout:
        raise SystemExit(f"Workspace already in use: {workspace_dir(ROOT)}") from None


if __name__ == "__main__":
    main()
