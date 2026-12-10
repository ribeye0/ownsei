"""A consistent, read-only snapshot for one track's result controls and editor."""

import json

from onsei.domain import Cue, Track
from onsei.storage import Store, read_cue
from onsei.versions import transcript_summaries
from onsei.snapshots import result_exports
from onsei.translation_contract import polluted
from onsei.translation_runs import run_summary


def public_cue(cue: Cue) -> dict:
    """Keep the original wire fields for clients that predate English support."""
    text = cue.translated_text
    return {**cue.model_dump(), "ja": cue.ja, "zh": text, "translated_text": text, "translated_override": cue.zh_override}


def track_view(store: Store, track_id: str, *, compact=False) -> dict:
    # Preserve the previous result-list endpoint's legacy capture behavior.
    # Migration finishes before the read transaction so the view stays coherent.
    store.ensure_legacy_result(track_id)
    with store.db() as db:
        db.execute("BEGIN")  # All reads, including active result IDs, share one SQLite snapshot.
        row = db.execute("SELECT payload FROM tracks WHERE id=?", (track_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown track")
        track = Track.model_validate_json(row[0])
        active = store._active_translation(db, track_id, track.active_version)
        raws = [
            r[0]
            for r in db.execute(
                "SELECT payload FROM cues WHERE track_id=? AND version=? ORDER BY ordinal",
                (track_id, track.active_version),
            )
        ]
        cues = [read_cue(c) for c in store.read_version_cues(db, raws, compact=compact)]
        versions = transcript_summaries(db, track_id)
        translations = []
        for result_id, model, created_at in db.execute(
            "SELECT id,model,created_at FROM translation_versions WHERE track_id=? AND version=? ORDER BY created_at DESC,rowid DESC",
            (track_id, track.active_version),
        ):
            rows = [
                json.loads(r[0])
                for r in db.execute("SELECT payload FROM translation_cues WHERE result_id=?", (result_id,))
            ]
            translations.append(
                {
                    "id": result_id,
                    "model": model,
                    "created_at": created_at,
                    "active": result_id == active,
                    "translated": sum(v["translation_status"] in ("translated", "manual") for v in rows),
                    "manual": sum(v["zh_override"] is not None for v in rows),
                    "stale": sum(
                        v["translation_status"] == "stale"
                        or (v["zh_override"] is None and polluted(v["zh_auto"]))
                        for v in rows
                    ),
                    **run_summary(store.run_metadata(result_id, db)),
                }
            )
        files = result_exports(db, track_id, cues)
        return {
            "track": track.model_dump(),
            "cues": [public_cue(c) for c in cues],
            "versions": versions,
            "translations": translations,
            "files": files,
        }
