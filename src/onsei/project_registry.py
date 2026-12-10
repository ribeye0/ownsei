"""Workspace project registration and transactional lookups."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from fastapi import HTTPException

from onsei.project_paths import project_location
from onsei.storage import Store
from onsei.user_paths import workspace_dir
from onsei.util import ROOT

REGISTRY = workspace_dir(ROOT) / "index.db"


@contextmanager
def registry():
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(REGISTRY)
    # Migrate existing installations without moving user-owned project directories.
    try:
        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            _initialize(db)
        with db:
            yield db
    finally:
        db.close()


def _initialize(db):
    db.execute("BEGIN IMMEDIATE")
    if db.execute("PRAGMA user_version").fetchone()[0]:
        db.commit()
        return
    db.execute("CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,path TEXT UNIQUE,trashed_at REAL)")
    if "trashed_at" not in {r[1] for r in db.execute("PRAGMA table_info(projects)")}:
        db.execute("ALTER TABLE projects ADD COLUMN trashed_at REAL")
    workspace = REGISTRY.parent
    for identity, saved in db.execute("SELECT id,path FROM projects").fetchall():
        try:
            location = project_location(workspace, identity, saved)
        except ValueError:
            continue  # External registration from a different operating system.
        if location == workspace / identity and location.parent == workspace:
            db.execute("UPDATE projects SET path=? WHERE id=?", (identity, identity))
    db.execute("PRAGMA user_version=1")
    db.commit()


def registered_project(db, project_id: str, include_trash=False) -> Store:
    row = db.execute("SELECT path,trashed_at FROM projects WHERE id=?", (project_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Unknown project")
    if row[1] is not None and not include_trash:
        raise HTTPException(410, "專案已刪除，請先從垃圾桶還原。")
    return Store(project_location(REGISTRY.parent, project_id, row[0]))


def project(project_id: str) -> Store:
    with registry() as db:
        return registered_project(db, project_id)
