"""Ordered SQLite migrations, run under the project schema lock."""

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from onsei.job_store import ACTIVE_JOB_PREDICATE
from onsei.translation_records import store_payload

PROJECT_SCHEMA_VERSION = 6


def migrate_project(store):
    with store.db() as db:
        if db.execute("PRAGMA user_version").fetchone()[0] < 2:
            if db.execute("SELECT COUNT(*) FROM cues").fetchone()[0]:
                backup = store.path / "project-before-versions.db"
                if not backup.exists():
                    temporary = backup.with_suffix(".tmp.db")
                    with closing(sqlite3.connect(temporary)) as target:
                        db.backup(target)
                    temporary.replace(backup)
            db.execute("BEGIN IMMEDIATE")
            for statement in """
                CREATE TABLE IF NOT EXISTS translation_versions(
                    id TEXT PRIMARY KEY, track_id TEXT, version TEXT, model TEXT, created_at REAL);
                CREATE TABLE IF NOT EXISTS translation_cues(
                    result_id TEXT, cue_id TEXT, payload TEXT, PRIMARY KEY(result_id,cue_id));
                CREATE TABLE IF NOT EXISTS active_translations(
                    track_id TEXT, version TEXT, result_id TEXT, PRIMARY KEY(track_id,version));
            """.split(";"):
                if statement.strip():
                    db.execute(statement)
            for row in db.execute("SELECT DISTINCT track_id,version FROM cues").fetchall():
                store._capture_legacy(db, row[0], row[1], compact=False)
            db.execute("PRAGMA user_version=2")
        if db.execute("PRAGMA user_version").fetchone()[0] < 3:
            backup = store.path / "project-before-result-times.db"
            # End the legacy migration transaction before SQLite backup.
            db.commit()
            if not backup.exists():
                with closing(sqlite3.connect(backup)) as target:
                    db.backup(target)
            db.execute("""CREATE TABLE IF NOT EXISTS transcript_versions(
                track_id TEXT, version TEXT, created_at REAL, estimated INTEGER,
                PRIMARY KEY(track_id,version))""")
            rows = db.execute("""SELECT track_id,version,MIN(rowid) AS insertion_order
                FROM cues GROUP BY track_id,version ORDER BY insertion_order""").fetchall()
            for track_id, version, _ in rows:
                raw = db.execute(
                    "SELECT payload FROM cues WHERE track_id=? AND version=?", (track_id, version)
                ).fetchall()
                files = []
                for (payload,) in raw:
                    provenance = json.loads(payload).get("provenance", {})
                    cache = (
                        provenance.get("alignment_diagnostic", {}).get("cache_file")
                        if provenance.get("extra_alignment")
                        else provenance.get("chunk", {}).get("output")
                    )
                    if cache:
                        path = Path(cache)
                        if path.is_file() and path.resolve().is_relative_to((store.path / "cache").resolve()):
                            files.append(path.stat().st_mtime)
                db.execute(
                    "INSERT OR IGNORE INTO transcript_versions VALUES (?,?,?,?)",
                    (track_id, version, max(files) if files else None, 1),
                )
            db.execute("PRAGMA user_version=3")
        if db.execute("PRAGMA user_version").fetchone()[0] < 4:
            db.commit()
            backup = store.path / "project-before-translation-runs.db"
            if not backup.exists():
                temporary = backup.with_suffix(".tmp.db")
                with closing(sqlite3.connect(temporary)) as target:
                    db.backup(target)
                temporary.replace(backup)
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS translation_runs(result_id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            db.execute("PRAGMA user_version=4")

        if db.execute("PRAGMA user_version").fetchone()[0] < 5:
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS translation_batches(
                result_id TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(result_id,id)) WITHOUT ROWID""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS delete_translation_batches AFTER DELETE ON translation_versions
                BEGIN DELETE FROM translation_batches WHERE result_id=OLD.id; END""")
            for (result,) in db.execute("SELECT id FROM translation_versions").fetchall():
                # Capture the small list of IDs before rewriting any variable-size rows.
                ids = db.execute(
                    "SELECT cue_id FROM translation_cues WHERE result_id=?", (result,)
                ).fetchall()
                for (cue_id,) in ids:
                    raw = db.execute(
                        "SELECT payload FROM translation_cues WHERE result_id=? AND cue_id=?",
                        (result, cue_id),
                    ).fetchone()[0]
                    value = json.loads(raw)
                    if value.get("translation"):
                        db.execute(
                            "UPDATE translation_cues SET payload=? WHERE result_id=? AND cue_id=?",
                            (store_payload(db, result, value), result, cue_id),
                        )
            db.execute("PRAGMA user_version=5")
            db.commit()
            # Vacated pages are reusable even if there is too little room to compact the file.
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            free = db.execute("PRAGMA freelist_count").fetchone()[0]
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            if free > pages // 4 and shutil.disk_usage(store.path).free > pages * page_size * 2:
                db.execute("VACUUM")

        if db.execute("PRAGMA user_version").fetchone()[0] < 6:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                f"CREATE INDEX IF NOT EXISTS active_jobs_only ON jobs(id) WHERE {ACTIVE_JOB_PREDICATE}"
            )
            db.execute("PRAGMA user_version=6")
