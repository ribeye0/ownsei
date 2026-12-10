"""Durable job requests, snapshots and worker state transitions."""

import json
import time
import uuid

from onsei.translation_records import compact_snapshot

ACTIVE_JOB_PREDICATE = "json_extract(payload,'$.status') IN ('queued','waiting','running','cancelling')"


class JobStore:
    def new_job(self, action: str, options: dict, *, resuming=False) -> dict:
        from copy import deepcopy

        from onsei.preferences import pin_translation_settings, translation_preferences, updated_preferences

        options = deepcopy(options)
        if action == "speech_translate":
            from onsei.s2tt_bundle import require_audio_only

            require_audio_only()
        if options.get("track_ids") == []:
            raise ValueError("請至少選擇一條音軌")
        project_settings = self.settings()
        overrides = options.get("translation_settings", {})
        settings = {**project_settings, **updated_preferences(project_settings, overrides), **overrides}
        if action in ("run", "translate", "speech_translate"):
            from onsei.catalog import (
                DEFAULT_TRANSLATION,
                S2TT_DEFAULT_QFORMER,
                S2TT_MODEL,
                require_translation_target,
            )
            from onsei.context import translation_options
            from onsei.terminology import enabled_terms, project_entries

            options.setdefault(
                "translation", S2TT_MODEL if action == "speech_translate" else DEFAULT_TRANSLATION
            )
            require_translation_target(options["translation"], settings["target_language"])
            if action == "speech_translate":
                if options.get("translation") != S2TT_MODEL or options.get("cue_ids"):
                    raise ValueError("語音直譯需要 S2TT 模型及整條音軌")
                options.setdefault("segment_generation", uuid.uuid4().hex)
            if options.get("translation") == S2TT_MODEL:
                from onsei.backend import normalize_execution

                execution = normalize_execution(options.get("execution"))
                if action == "speech_translate":
                    execution["vad_engine"] = "firered"
                from onsei.s2tt_bundle import speech_device

                options["execution"] = {**execution, "llm_device": speech_device(execution["llm_device"])}

            options["translation_options"] = translation_options(
                {"translation_options": options.get("translation_options") or {}},
                options["translation"],
            )
            if action == "speech_translate":
                options["translation_options"]["names"] = False

            target = settings["target_language"]
            if target == "en":
                options["translation_options"]["names"] = False

            if options.get("translation") == S2TT_MODEL and (
                not resuming or "qformer" in options["translation_options"]
            ):
                from onsei.models import model_dir
                from onsei.s2tt_bundle import qformer_weights

                simplified = settings.get("target_language") == "zh-Hans"
                directory = model_dir(S2TT_MODEL)
                choice = options["translation_options"].get("qformer")
                if choice is None:
                    choice = S2TT_DEFAULT_QFORMER["zh-Hans" if simplified else "zh-Hant"]
                    if not (directory / f"qformer-{choice}.safetensors").is_file():
                        legacy = "hans-300" if simplified else "hant-a"
                        if not simplified or (directory / "qformer-hans-300.safetensors").is_file():
                            choice = legacy
                    options["translation_options"]["qformer"] = choice
                if choice.startswith("hans-") != simplified:
                    raise ValueError("Q-Former 與目標語言不符")
                qformer_weights(directory, choice, verify=False)

            entries = project_entries(project_settings, target)
            options.setdefault(
                "translation_context",
                {
                    "notes": project_settings.get("notes", ""),
                    **(
                        {"glossary_entries_en": entries}
                        if target == "en"
                        else {"glossary_entries": entries, "glossary": enabled_terms(entries)}
                    ),
                },
            )
        options["translation_settings"] = (
            pin_translation_settings(settings)
            if action in ("run", "translate", "speech_translate")
            else translation_preferences(settings)
        )
        if action in ("run", "transcribe") and options.get("fresh_asr"):
            options.setdefault(
                "asr_generations",
                {
                    t.id: uuid.uuid4().hex
                    for t in self.tracks()
                    if options.get("track_ids") is None or t.id in options["track_ids"]
                },
            )
        if action in ("translate", "export"):
            options.setdefault(
                "transcript_versions",
                {
                    t.id: t.active_version
                    for t in self.tracks()
                    if not options.get("track_ids") or t.id in options["track_ids"]
                },
            )
            if action in ("export",):
                with self.db() as db:
                    options.setdefault(
                        "translation_versions",
                        {
                            t: self._active_translation(db, t, v)
                            for t, v in options["transcript_versions"].items()
                        },
                    )
            if action == "translate" and "input_snapshots" not in options:
                options["input_snapshots"] = {
                    t: compact_snapshot(self.input_snapshot(t, v))
                    for t, v in options["transcript_versions"].items()
                    if v and self.has_cues(t, v)
                }
        for snapshot in options.get("input_snapshots", {}).values():
            snapshot["settings"] = {**snapshot["settings"], **options["translation_settings"]}
            if options.get("translation_options"):
                snapshot["settings"]["translation_options"] = options["translation_options"]
        job = {
            "id": uuid.uuid4().hex,
            "action": action,
            "options": options,
            "status": "queued",
            "progress": 0,
            "message": "Waiting",
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        self.save_job(job)
        return job

    def save_job(self, job: dict) -> None:
        job["updated_at"] = time.time()
        with self.db(write=True) as db:
            previous = db.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            if previous:
                current = json.loads(previous[0])
                # A worker's stale in-memory status must not undo a cancellation.
                if current["status"] in ("cancelling", "cancelled") and job["status"] in (
                    "queued",
                    "waiting",
                    "running",
                    "completed",
                    "failed",
                ):
                    job.update(status=current["status"], message=current["message"])
                if current.get("cancel_requested_at"):
                    job["cancel_requested_at"] = current["cancel_requested_at"]
            db.execute(
                "INSERT INTO jobs VALUES (?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                (job["id"], json.dumps(job)),
            )

    def update_job_if_status(self, job_id, statuses, *, observed_at=None, **changes):
        """Apply a launcher or worker transition without overwriting newer progress."""
        with self.db(write=True) as db:
            row = db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return None
            job = json.loads(row[0])
            if job["status"] not in statuses or (
                observed_at is not None and job["updated_at"] != observed_at
            ):
                return None
            job.update(**changes, updated_at=time.time())
            db.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(job), job_id))
            return job

    def job(self, job_id: str) -> dict:
        with self.db() as db:
            row = db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError("Unknown job")
            return json.loads(row[0])

    def jobs(self) -> list[dict]:
        with self.db() as db:
            return [
                json.loads(r[0]) for r in db.execute("SELECT payload FROM jobs ORDER BY rowid DESC LIMIT 50")
            ]

    def active_jobs(self) -> list[dict]:
        with self.db() as db:
            return [
                json.loads(row[0])
                for row in db.execute(
                    f"SELECT payload FROM jobs INDEXED BY active_jobs_only WHERE {ACTIVE_JOB_PREDICATE} ORDER BY rowid"
                )
            ]

    def has_active_jobs(self) -> bool:
        with self.db() as db:
            return (
                db.execute(
                    f"SELECT 1 FROM jobs INDEXED BY active_jobs_only WHERE {ACTIVE_JOB_PREDICATE} LIMIT 1"
                ).fetchone()
                is not None
            )
