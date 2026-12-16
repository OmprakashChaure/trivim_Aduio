"""Queries for recordings and their tracks."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app.repositories.transcripts import escape_like

_SUMMARY_SQL = (
    "SELECT r.id,r.title,r.source_type,r.status,r.original_filename,r.created_at,r.duration_ms,j.provider_key,j.model FROM recordings r "
    "LEFT JOIN transcription_jobs j ON j.rowid = (SELECT rowid FROM transcription_jobs WHERE recording_id = r.id ORDER BY created_at DESC, rowid DESC LIMIT 1)"
)
SORTS = {
    "newest": "r.created_at DESC", "oldest": "r.created_at", "title": "r.title COLLATE NOCASE", "longest": "r.duration_ms DESC",
}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def list_recordings(
    db: sqlite3.Connection,
    *,
    query: str = "",
    source_type: str | None = None,
    status: str | None = None,
    provider: str | None = None,
    since: str | None = None,
    sort: str = "newest",
    limit: int = 200,
    offset: int = 0,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    values: list[Any] = []
    if query:
        clauses.append("(r.title LIKE ? ESCAPE '\\' OR r.original_filename LIKE ? ESCAPE '\\')")
        values += [escape_like(query)] * 2
    for clause, value in (("r.source_type = ?", source_type), ("r.status = ?", status), ("r.created_at >= ?", since),
                          ("EXISTS(SELECT 1 FROM transcription_jobs p WHERE p.recording_id = r.id AND p.provider_key = ?)", provider)):
        if value:
            clauses.append(clause)
            values.append(value)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = db.execute(f"{_SUMMARY_SQL}{where} ORDER BY {SORTS[sort]}, r.id LIMIT ? OFFSET ?", (*values, limit, offset))
    return [dict(row) for row in rows]


def get_recording(db: sqlite3.Connection, recording_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT id,title,source_type,status,original_filename,created_at,duration_ms,media_path,updated_at,metadata_json FROM recordings WHERE id = ?", (recording_id,)
    ).fetchone()
    if row is None:
        return None
    recording = dict(row)
    recording["metadata"] = json.loads(recording.pop("metadata_json"))
    return recording


def create_recording(
    db: sqlite3.Connection, recording_id: str, *, title: str, source_type: str, status: str, metadata: dict[str, Any],
    original_filename: str | None = None, media_path: str | None = None, duration_ms: int | None = None,
) -> None:
    now = _now()
    with db:
        db.execute(
            "INSERT INTO recordings(id,title,source_type,original_filename,media_path,duration_ms,status,created_at,updated_at,metadata_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (recording_id, title, source_type, original_filename, media_path, duration_ms, status, now, now, json.dumps(metadata, ensure_ascii=False)),
        )


def tracks(db: sqlite3.Connection, recording_id: str) -> list[dict[str, Any]]:
    return [dict(row) for row in db.execute(
        "SELECT source_type,media_path,sample_rate,channels,start_offset_ms,duration_ms,codec FROM recording_tracks WHERE recording_id = ? ORDER BY source_type", (recording_id,)
    )]


def media_paths(db: sqlite3.Connection, recording: dict[str, Any]) -> list[str]:
    """Every library file that belongs to a recording, once each."""
    return list(dict.fromkeys(path for path in (recording["media_path"], *(t["media_path"] for t in tracks(db, recording["id"]))) if path))


def save_captured_audio(
    db: sqlite3.Connection, recording_id: str, media_path: str, duration_ms: int, saved_tracks: list[dict[str, Any]], metadata: dict[str, Any]
) -> None:
    """Attach finished audio to its recording. A status set by the transcript is left alone."""
    with db:
        db.execute("DELETE FROM recording_tracks WHERE recording_id = ?", (recording_id,))
        db.executemany(
            "INSERT INTO recording_tracks(id,recording_id,source_type,media_path,sample_rate,channels,start_offset_ms,duration_ms,codec) VALUES(?,?,?,?,?,?,0,?,?)",
            [(str(uuid4()), recording_id, t["source_type"], t["media_path"], t["sample_rate"], t["channels"], t["duration_ms"], t["codec"]) for t in saved_tracks],
        )
        db.execute(
            "UPDATE recordings SET media_path = ?, duration_ms = ?, metadata_json = ?, updated_at = ?, "
            "status = CASE status WHEN 'recording' THEN 'recorded' ELSE status END WHERE id = ?",
            (media_path, duration_ms, json.dumps(metadata, ensure_ascii=False), _now(), recording_id),
        )


def set_status(db: sqlite3.Connection, recording_id: str, status: str) -> None:
    with db:
        db.execute("UPDATE recordings SET status = ?, updated_at = ? WHERE id = ?", (status, _now(), recording_id))


def forget_media(db: sqlite3.Connection, recording_id: str) -> None:
    with db:
        db.execute("DELETE FROM recording_tracks WHERE recording_id = ?", (recording_id,))
        db.execute("UPDATE recordings SET media_path = NULL, updated_at = ? WHERE id = ?", (_now(), recording_id))


def unfinished_captures(db: sqlite3.Connection) -> list[str]:
    return [row[0] for row in db.execute("SELECT id FROM recordings WHERE status = 'recording'")]


def delete_recording(db: sqlite3.Connection, recording_id: str) -> None:
    with db:
        db.execute("DELETE FROM recordings WHERE id = ?", (recording_id,))


def library_summary(db: sqlite3.Connection) -> dict[str, int]:
    row = db.execute("SELECT COUNT(*), COALESCE(SUM(duration_ms),0) FROM recordings").fetchone()
    return {"recordings": row[0], "duration_ms": row[1]}
