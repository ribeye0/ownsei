import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from filelock import Timeout

from onsei.desktop import saved_workspace
from onsei.user_paths import workspace_lock
from onsei.util import ROOT


def test_saved_workspace_is_not_silently_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr("onsei.desktop.config_dir", lambda: tmp_path)
    monkeypatch.setattr("onsei.desktop.data_dir", lambda: tmp_path)
    assert saved_workspace() == tmp_path / "workspace"
    saved = tmp_path / "unmounted"
    (tmp_path / "desktop.json").write_text(json.dumps({"workspace": str(saved)}))
    with pytest.raises(ValueError, match="Workspace unavailable"):
        saved_workspace()
    assert not saved.exists()


def test_desktop_private_session_and_workspace_lock(tmp_path, monkeypatch):
    workspace = tmp_path / "work"
    monkeypatch.setenv("OWNSEI_WORKSPACE", str(workspace))
    env = {**os.environ, "OWNSEI_RUNTIME_STATE": str(tmp_path / "state"),
           "XDG_CONFIG_HOME": str(tmp_path), "APPDATA": str(tmp_path),
           "ONSEI_ROOT": str(tmp_path), "PYTHONPATH": str(ROOT / "src")}
    static = tmp_path / "frontend" / "dist"
    static.mkdir(parents=True)
    (static / "index.html").write_text("Ownsei")
    process = subprocess.Popen([sys.executable, "-um", "onsei.desktop"], text=True, encoding="utf-8",
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    try:
        with ThreadPoolExecutor() as pool:
            def event():
                return json.loads(pool.submit(process.stdout.readline).result(timeout=15))

            ready = event()
            with pytest.raises(Timeout), workspace_lock(tmp_path):
                pass
            with httpx.Client(base_url=f"http://127.0.0.1:{ready['port']}", trust_env=False) as client:
                assert client.get("/api/projects").status_code == 403
                assert client.get(ready["path"]).status_code == 303
                assert client.get(ready["path"]).status_code != 303
                assert client.post("/api/desktop/close", headers={"Origin": "http://localhost:1"}).status_code == 403
                assert client.get("/").text == "Ownsei"
                assert client.post("/api/projects", json={"title": "日本語 test"}).is_success
                pick = pool.submit(client.post, "/api/native-picker", json={"kind": "directory"})
                request = event()
                assert request["event"] == "pick" and request["kind"] == "directory"
                process.stdin.write(json.dumps({"action": "picked", "id": request["id"], "path": None}) + "\n")
                process.stdin.flush()
                assert pick.result(timeout=5).json() == {"path": None}
                process.stdin.write('{"action":"close"}\n')
                process.stdin.flush()
                assert event()["busy"] is False
                assert client.post("/api/projects", json={"title": "too late"}).status_code == 409
    finally:
        process.stdin.close()
        try:
            assert process.wait(timeout=8) == 0
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    with workspace_lock(tmp_path):
        assert (workspace / "index.db").is_file()


def test_windows_http_late_post_after_close():
    import asyncio
    import h11
    from unittest.mock import Mock
    from uvicorn import Config
    from uvicorn.server import ServerState
    from onsei.desktop import WindowsDesktopHTTP

    async def simulate():
        config = Config(lambda *_: None, http=WindowsDesktopHTTP, log_config=None)
        protocol = WindowsDesktopHTTP(config, ServerState(), {})
        transport = protocol.transport = Mock()
        transport.is_closing.return_value = True
        protocol.conn.receive_data(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        protocol.conn.next_event()
        protocol.conn.next_event()
        protocol.conn.send(h11.Response(status_code=200, headers=[("Content-Length", "0")]))
        protocol.conn.send(h11.EndOfMessage())
        protocol.conn.send(h11.ConnectionClosed())
        protocol.data_received(b"POST /api/projects HTTP/1.1\r\nHost: localhost\r\n\r\n")
        transport.is_closing.return_value = False
        protocol.send_400_response("Invalid HTTP request received.")
        transport.write.assert_not_called()
        transport.close.assert_called_once()

        # A malformed request on a fresh connection still gets a real HTTP 400.
        fresh = WindowsDesktopHTTP(config, ServerState(), {})
        fresh.transport = Mock()
        fresh.transport.is_closing.return_value = False
        fresh.data_received(b"INVALID HTTP !!\r\n\r\n")
        assert fresh.transport.write.call_args_list[0].args[0].startswith(b"HTTP/1.1 400")

    asyncio.run(simulate())
