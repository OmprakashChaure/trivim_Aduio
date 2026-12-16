"""Queries for transcription jobs."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app.providers.base import TranscriptionResult
from app.repositories import transcripts

ACTIVE = ("queued", "preparing", "transcribing")
_ACTIVE_SQL = "('queued','preparing','transcribing')"
_JOB_COLUMNS = "id,recording_id,provider_key,model,mode,language_mode,requested_language,status,progress_value,error_code,error_message_safe,created_at,started_at,completed_at"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _job(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row else None


def get_job(db: sqlite3.Connection, job_id: str) -> dict[str, Any] | None:
    return _job(db.execute(f"SELECT {_JOB_COLUMNS} FROM transcription_jobs WHERE id = ?", (job_id,)).fetchone())


def latest_job(db: sqlite3.Connection, recording_id: str) -> dict[str, Any] | None:
    return _job(db.execute(
        f"SELECT {_JOB_COLUMNS} FROM transcription_jobs WHERE recording_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1", (recording_id,)
    ).fetchone())


def has_active_job(db: sqlite3.Connection, recording_id: str) -> bool:
    return db.execute(
        f"SELECT 1 FROM transcription_jobs WHERE recording_id = ? AND status IN {_ACTIVE_SQL}", (recording_id,)
    ).fetchone() is not None


def create_job(db: sqlite3.Connection, recording_id: str, provider_key: str, model: str, language: str | None) -> str:
    job_id = str(uuid4())
    with db:
        db.execute(
            "INSERT INTO transcription_jobs(id,recording_id,provider_key,model,mode,language_mode,requested_language,status,created_at) VALUES(?,?,?,?,'file',?,?,'queued',?)",
            (job_id, recording_id, provider_key, model, "manual" if language else "auto", language, _now()),
        )
        db.execute("UPDATE recordings SET status = 'transcribing', updated_at = ? WHERE id = ?", (_now(), recording_id))
    return job_id


def create_live_job(db: sqlite3.Connection, recording_id: str, provider_key: str, model: str, language: str | None) -> str:
    """A live job runs for as long as its recording, whose status already says so."""
    job_id, now = str(uuid4()), _now()
    with db:
        db.execute(
            "INSERT INTO transcription_jobs(id,recording_id,provider_key,model,mode,language_mode,requested_language,status,created_at,started_at) VALUES(?,?,?,?,'stream',?,?,'transcribing',?,?)",
            (job_id, recording_id, provider_key, model, "manual" if language else "auto", language, now, now),
        )
    return job_id


def set_running(db: sqlite3.Connection, job_id: str, status: str, progress: float | None = None) -> None:
    with db:
        db.execute(
            "UPDATE transcription_jobs SET status = ?, progress_value = ?, started_at = COALESCE(started_at, ?) WHERE id = ?",
            (status, progress, _now(), job_id),
        )


def finish_without_transcript(db: sqlite3.Connection, job_id: str, status: str, code: str | None = None, message: str | None = None) -> None:
    """End a job as failed or cancelled. Text already saved for the recording is kept."""
    with db:
        db.execute(
            "UPDATE transcription_jobs SET status = ?, error_code = ?, error_message_safe = ?, progress_value = NULL, completed_at = ? WHERE id = ?",
            (status, code, message, _now(), job_id),
        )
        db.execute(
            "UPDATE recordings SET updated_at = ?, status = CASE "
            "WHEN EXISTS(SELECT 1 FROM transcripts t WHERE t.recording_id = recordings.id) THEN 'transcribed' "
            "WHEN ? = 'failed' THEN 'transcription_failed' WHEN source_type = 'file' THEN 'imported' ELSE 'recorded' END "
            "WHERE id = (SELECT recording_id FROM transcription_jobs WHERE id = ?)",
            (_now(), status, job_id),
        )


def complete_job(db: sqlite3.Connection, job_id: str, result: TranscriptionResult) -> None:
    """Save the transcript and mark the job complete together, so neither exists without the other."""
    with db:
        transcripts.create(db, job_id, result.text, result.languages, result.segments)
        _mark_complete(db, job_id)


def complete_live_job(db: sqlite3.Connection, job_id: str) -> None:
    with db:
        _mark_complete(db, job_id)


def _mark_complete(db: sqlite3.Connection, job_id: str) -> None:
    now = _now()
    db.execute("UPDATE transcription_jobs SET status = 'completed', progress_value = NULL, completed_at = ? WHERE id = ?", (now, job_id))
    db.execute(
        "UPDATE recordings SET status = 'transcribed', updated_at = ? WHERE id = (SELECT recording_id FROM transcription_jobs WHERE id = ?)", (now, job_id)
    )


def active_job_ids(db: sqlite3.Connection) -> list[str]:
    return [row[0] for row in db.execute(f"SELECT id FROM transcription_jobs WHERE status IN {_ACTIVE_SQL}")]
