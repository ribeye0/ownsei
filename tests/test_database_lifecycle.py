"""SQLite handles must close before database rename, copy cleanup or deletion."""

from contextlib import closing
from pathlib import Path
import sqlite3

import pytest
from fastapi.testclient import TestClient

from onsei import api, modelmanager, project_copy
from onsei.storage import Store
from onsei.schema import PROJECT_SCHEMA_VERSION
from onsei.util import file_hash


@pytest.fixture
def handles(monkeypatch):
    opened = []
    connect = sqlite3.connect
    replace = Path.replace

    class Connection(sqlite3.Connection):
        closed = False

        def close(self):
            super().close()
            self.closed = True

    def tracked(*args, **kwargs):
        db = connect(*args, **kwargs, factory=Connection)
        db.filename = Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve()
        opened.append(db)  # Hold references so garbage collection cannot hide leaks.
        return db

    def windows_replace(path, target):
        if any(not db.closed and db.filename == path.resolve() for db in opened):
            raise PermissionError("WinError 32: database is still open")
        return replace(path, target)

    monkeypatch.setattr(sqlite3, "connect", tracked)
    monkeypatch.setattr(Path, "replace", windows_replace)
    yield opened
    for db in opened:
        if not db.closed:
            db.close()


def test_project_create_list_and_permanent_delete_release_database_files(tmp_path, monkeypatch, handles):
    monkeypatch.setattr(api, "ROOT", tmp_path)
    monkeypatch.setattr("onsei.project_registry.REGISTRY", tmp_path / "workspace/index.db")
    client = TestClient(api.app, base_url="http://127.0.0.1")
    response = client.post("/api/projects", json={"title": "新專案"})
    assert response.status_code == 200, response.text
    identity = response.json()["id"]
    rows = client.get("/api/projects").json()
    assert rows[0]["id"] == identity and rows[0]["title"] == "新專案"
    project = Path(rows[0]["path"])
    assert not list(project.glob("*.tmp.db"))
    assert client.delete(f"/api/projects/{identity}").status_code == 200
    response = client.delete(f"/api/projects/{identity}/purge")
    assert response.status_code == 200, response.text
    assert not project.exists()
    assert handles and all(db.closed for db in handles)


def test_retry_after_interrupted_migration_preserves_data_and_valid_backup(tmp_path, handles):
    store = Store.create(tmp_path / "project", "保留的專案")
    with store.db() as db:
        db.execute("DROP TABLE translation_runs")
        db.execute("PRAGMA user_version=3")
    backup = store.path / "project-before-translation-runs.db"
    backup.unlink()
    temporary = backup.with_suffix(".tmp.db")
    with store.db() as db, closing(sqlite3.connect(temporary)) as target:
        db.backup(target)
    reopened = Store(store.path)
    assert reopened.settings()["title"] == "保留的專案"
    with reopened.db() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == PROJECT_SCHEMA_VERSION
    with closing(sqlite3.connect(backup)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
    assert not temporary.exists()
    assert all(db.closed for db in handles)


def test_copy_closes_source_and_target_and_commits_job_cleanup(tmp_path, handles):
    original = Store.create(tmp_path / "原始 # 專案", "原始資料")
    original.new_job("translate", {"translation": "index-translate-9b"})
    before = file_hash(original.path / "project.db")
    copied = project_copy.copy_project(original.path, tmp_path / "複製專案")
    assert copied.settings()["title"] == "原始資料"
    assert copied.jobs() == []
    assert len(original.jobs()) == 1
    assert file_hash(original.path / "project.db") == before
    assert all(db.closed for db in handles)


def test_failed_copy_can_remove_destination_without_open_database_handles(tmp_path, monkeypatch, handles):
    original = Store.create(tmp_path / "original", "source")
    destination = tmp_path / "copy"
    monkeypatch.setattr(project_copy, "Store", lambda _: (_ for _ in ()).throw(ValueError("invalid copy")))
    with pytest.raises(ValueError, match="invalid copy"):
        project_copy.copy_project(original.path, destination)
    assert not destination.exists()
    assert all(db.closed for db in handles)


def test_model_management_closes_workspace_index(tmp_path, monkeypatch, handles):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    with closing(sqlite3.connect(workspace / "index.db")) as db:
        db.execute("CREATE TABLE projects(id TEXT,path TEXT)")
    monkeypatch.setattr(modelmanager, "ROOT", tmp_path)
    assert not modelmanager.tasks_pending()
    assert all(db.closed for db in handles)


@pytest.mark.parametrize("keep_original", [False, True])
def test_copied_legacy_registry_uses_local_projects_and_preserves_external_registration(
    tmp_path, monkeypatch, keep_original
):
    import shutil

    old, new = (tmp_path / name / "workspace" for name in ("old", "new"))
    original = Store.create(old / "abc", "before upgrade")
    external = Store.create(tmp_path / "elsewhere", "external")
    with closing(sqlite3.connect(old / "index.db")) as db, db:
        db.execute("CREATE TABLE projects(id TEXT PRIMARY KEY,path TEXT UNIQUE,trashed_at REAL)")
        db.executemany(
            "INSERT INTO projects VALUES (?,?,?)",
            [
                ("abc", str(original.path), 1),
                ("ext", str(external.path), None),
            ],
        )
    shutil.copytree(old, new)
    if not keep_original:
        shutil.rmtree(old)
    monkeypatch.setattr(api, "ROOT", new.parent)
    monkeypatch.setattr("onsei.project_registry.REGISTRY", new / "index.db")
    monkeypatch.setattr(modelmanager, "ROOT", new.parent)
    assert api.projects(trashed=True)[0]["path"] == str(new / "abc")
    api.restore_project("abc")
    copied = api.project("abc")
    copied.update_settings({"title": "after upgrade"})
    assert not keep_original or original.settings()["title"] == "before upgrade"
    assert api.create_project(api.CreateProject(title="reopen", path=str(copied.path)))["id"] == "abc"
    assert api.project("ext").path == external.path
    with api.registry() as db:
        assert dict(db.execute("SELECT id,path FROM projects")) == {"abc": "abc", "ext": str(external.path)}
    copied.new_job("translate", {"translation": "index-translate-9b"})
    assert modelmanager.tasks_pending()


def test_reclaim_only_identified_legacy_vad_environments(tmp_path):
    from onsei.segmentation import retire_legacy_vad

    state = tmp_path / ".runtime-envs"
    env = state / "vad"
    env.mkdir(parents=True)
    (env / "pyvenv.cfg").touch()
    marker = env / "onsei-runtime.json"
    marker.write_text("{}")
    assert not retire_legacy_vad(state) and env.exists()
    marker.write_text(
        '{"python":"3.12","lock_sha256":"1a06ca3ee7348be3ed252286f4a920393f5feeea55da710af01076912c07271d"}'
    )
    assert retire_legacy_vad(state) and not env.exists()
    assert not retire_legacy_vad(state)


def test_upgrade_indexes_existing_jobs_and_tracks_worker_transitions(tmp_path):
    store = Store.create(tmp_path / "project", "existing project")
    active = store.new_job("transcribe", {})
    with store.db(write=True) as db:
        db.execute("DROP INDEX active_jobs_only")
        db.execute("PRAGMA user_version=5")
        db.executemany(
            """INSERT INTO jobs VALUES (?,json_object('id',?,'status','completed'))""",
            [(str(i), str(i)) for i in range(55)],
        )

    reopened = Store(store.path)
    assert all(job["id"] != active["id"] for job in reopened.jobs())
    assert reopened.has_active_jobs()
    assert [job["id"] for job in reopened.active_jobs()] == [active["id"]]
    for before, after in [("queued", "waiting"), ("waiting", "running"), ("running", "cancelling")]:
        reopened.update_job_if_status(active["id"], {before}, status=after)
        assert reopened.active_jobs()[0]["status"] == after
    reopened.update_job_if_status(active["id"], {"cancelling"}, status="cancelled")
    assert not reopened.has_active_jobs()
    assert reopened.job(active["id"])["status"] == "cancelled"


def test_registry_read_succeeds_during_uncommitted_write(tmp_path, monkeypatch):
    from onsei import project_registry

    monkeypatch.setattr(project_registry, "REGISTRY", tmp_path / "workspace" / "index.db")
    identity = api.create_project(api.CreateProject(title="registered"))["id"]
    with project_registry.registry() as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE projects SET trashed_at=1 WHERE id=?", (identity,))
        assert project_registry.project(identity).settings()["title"] == "registered"
        writer.rollback()
