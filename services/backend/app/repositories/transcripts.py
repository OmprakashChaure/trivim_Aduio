"""Queries for transcripts, their segments and their saved versions."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app.domain.transcripts import joined_text
from app.providers.base import Segment

SNIPPET_CONTEXT = 60


class RevisionConflict(Exception):
    """The transcript was saved again after the caller read it."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def escape_like(query: str) -> str:
    return "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def create(db: sqlite3.Connection, job_id: str, text: str, languages: list[str], segments: list[Segment]) -> str:
    """Runs inside the caller's transaction."""
    transcript_id, now = str(uuid4()), _now()
    db.execute(
        "INSERT INTO transcripts(id,recording_id,job_id,raw_text,edited_text,language,created_at,updated_at) "
        "SELECT ?,recording_id,id,?,?,?,?,? FROM transcription_jobs WHERE id = ?",
        (transcript_id, text, text, ",".join(languages) or None, now, now, job_id),
    )
    speakers: dict[str, str] = {}
    for reference in dict.fromkeys(s.speaker for s in segments if s.speaker):
        speakers[reference] = str(uuid4())
        db.execute(
            "INSERT INTO speakers(id,transcript_id,provider_speaker_ref,display_name) VALUES(?,?,?,?)",
            (speakers[reference], transcript_id, reference, f"Speaker {reference}"),
        )
    db.executemany(
        "INSERT INTO transcript_segments(id,transcript_id,sequence,start_ms,end_ms,text,speaker_id) VALUES(?,?,?,?,?,?,?)",
        [(str(uuid4()), transcript_id, i, s.start_ms, s.end_ms, s.text, speakers.get(s.speaker or "")) for i, s in enumerate(segments)],
    )
    return transcript_id


def append_live_segment(db: sqlite3.Connection, job_id: str, text: str, start_ms: int, end_ms: int, source: str,
                        speaker: str | None = None, label: str = "Speaker") -> tuple[str, str | None]:
    """Save one finished piece of live text at once, so a crash loses nothing already shown.

    Returns the segment's id and its speaker's display name."""
    with db:
        row = db.execute("SELECT id FROM transcripts WHERE job_id = ?", (job_id,)).fetchone()
        transcript_id = row[0] if row else create(db, job_id, "", [], [])
        speaker_id, name = _live_speaker(db, transcript_id, source, speaker, label) if speaker else (None, None)
        segment_id = str(uuid4())
        db.execute(
            "INSERT INTO transcript_segments(id,transcript_id,sequence,start_ms,end_ms,text,source_track,speaker_id) "
            "SELECT ?,?,COALESCE(MAX(sequence),-1)+1,?,?,?,?,? FROM transcript_segments WHERE transcript_id = ?",
            (segment_id, transcript_id, start_ms, end_ms, text, source, speaker_id, transcript_id),
        )
        whole = joined_text(_segments(db, transcript_id))
        db.execute("UPDATE transcripts SET raw_text = ?, edited_text = ?, updated_at = ? WHERE id = ?", (whole, whole, _now(), transcript_id))
    return segment_id, name


def _live_speaker(db: sqlite3.Connection, transcript_id: str, source: str, speaker: str, label: str) -> tuple[str, str]:
    """Find or add a speaker. Names count up within a source in the order people are first heard."""
    known = {row["provider_speaker_ref"]: (row["id"], row["display_name"]) for row in db.execute(
        "SELECT id,provider_speaker_ref,display_name FROM speakers WHERE transcript_id = ?", (transcript_id,))}
    reference = f"{source}:{speaker}"
    if reference not in known:
        number = sum(key.startswith(f"{source}:") for key in known) + 1
        known[reference] = str(uuid4()), f"{label} {number}"
        db.execute("INSERT INTO speakers(id,transcript_id,provider_speaker_ref,display_name) VALUES(?,?,?,?)",
                   (known[reference][0], transcript_id, reference, known[reference][1]))
    return known[reference]


def _segments(db: sqlite3.Connection, transcript_id: str) -> list[dict[str, Any]]:
    # Ordered by time because two live sources finish their sentences out of turn.
    return [dict(row) for row in db.execute(
        "SELECT g.id,g.start_ms,g.end_ms,COALESCE(g.edited_text,g.text) AS text,s.display_name AS speaker,g.source_track AS source "
        "FROM transcript_segments g LEFT JOIN speakers s ON s.id = g.speaker_id "
        "WHERE g.transcript_id = ? ORDER BY COALESCE(g.start_ms,0), g.sequence", (transcript_id,),
    )]


_SQL = (
    "SELECT t.id,t.recording_id,t.job_id,t.edited_text AS text,t.language,t.revision,t.created_at,t.updated_at,j.provider_key,j.model,j.mode "
    "FROM transcripts t LEFT JOIN transcription_jobs j ON j.id = t.job_id "
)


def get(db: sqlite3.Connection, transcript_id: str) -> dict[str, Any] | None:
    row = db.execute(_SQL + "WHERE t.id = ?", (transcript_id,)).fetchone()
    return dict(row) | {"segments": _segments(db, transcript_id)} if row else None


def latest(db: sqlite3.Connection, recording_id: str) -> dict[str, Any] | None:
    ids = [row["id"] for row in for_recording(db, recording_id)]
    return get(db, ids[0]) if ids else None


def for_recording(db: sqlite3.Connection, recording_id: str) -> list[dict[str, Any]]:
    """Newest first, without their text."""
    return [dict(row) for row in db.execute(
        "SELECT t.id,t.created_at,j.provider_key,j.model FROM transcripts t LEFT JOIN transcription_jobs j ON j.id = t.job_id "
        "WHERE t.recording_id = ? ORDER BY t.created_at DESC, t.rowid DESC", (recording_id,),
    )]


def _snapshot(db: sqlite3.Connection, transcript_id: str, expected_revision: int) -> None:
    """Keep the version that is about to be replaced."""
    row = db.execute("SELECT revision,edited_text FROM transcripts WHERE id = ?", (transcript_id,)).fetchone()
    if row["revision"] != expected_revision:
        raise RevisionConflict
    segments = {row["id"]: row["text"] for row in _segments(db, transcript_id)}
    db.execute(
        "INSERT INTO transcript_revisions(id,transcript_id,revision_number,text_snapshot,segments_json,created_at) VALUES(?,?,?,?,?,?)",
        (str(uuid4()), transcript_id, row["revision"], row["edited_text"], json.dumps(segments, ensure_ascii=False), _now()),
    )


def _apply(db: sqlite3.Connection, transcript_id: str, text: str, segments: dict[str, str]) -> None:
    # A segment that matches the provider's wording is not marked as edited.
    db.executemany(
        "UPDATE transcript_segments SET edited_text = NULLIF(?, text) WHERE id = ? AND transcript_id = ?",
        [(value, key, transcript_id) for key, value in segments.items()],
    )
    if segments:
        text = joined_text(_segments(db, transcript_id))
    db.execute("UPDATE transcripts SET edited_text = ?, revision = revision + 1, updated_at = ? WHERE id = ?", (text, _now(), transcript_id))


def save_edit(db: sqlite3.Connection, transcript_id: str, expected_revision: int, text: str, segments: dict[str, str]) -> None:
    """Save a correction. With segments, the whole text follows from them and `text` is ignored."""
    with db:
        _snapshot(db, transcript_id, expected_revision)
        _apply(db, transcript_id, text, segments)


def revisions(db: sqlite3.Connection, transcript_id: str) -> list[dict[str, Any]]:
    return [dict(row) for row in db.execute(
        "SELECT revision_number AS revision,created_at FROM transcript_revisions WHERE transcript_id = ? ORDER BY revision_number DESC", (transcript_id,)
    )]


def restore(db: sqlite3.Connection, transcript_id: str, expected_revision: int, revision: int) -> bool:
    """Bring an earlier version back as a new version. Revision 1 is the provider's own text."""
    row = db.execute(
        "SELECT text_snapshot,segments_json FROM transcript_revisions WHERE transcript_id = ? AND revision_number = ?", (transcript_id, revision)
    ).fetchone()
    if row is None:
        return False
    save_edit(db, transcript_id, expected_revision, row["text_snapshot"], json.loads(row["segments_json"] or "{}"))
    return True


def delete(db: sqlite3.Connection, transcript_id: str) -> None:
    with db:
        recording_id = db.execute("SELECT recording_id FROM transcripts WHERE id = ?", (transcript_id,)).fetchone()[0]
        db.execute("DELETE FROM transcripts WHERE id = ?", (transcript_id,))
        db.execute(
            "UPDATE recordings SET updated_at = ?, status = CASE WHEN EXISTS(SELECT 1 FROM transcripts t WHERE t.recording_id = recordings.id) "
            "THEN status WHEN source_type = 'file' THEN 'imported' ELSE 'recorded' END WHERE id = ?", (_now(), recording_id),
        )


def search(db: sqlite3.Connection, query: str, limit: int) -> list[dict[str, Any]]:
    """Plain substring search: SQLite's word index splits Hindi and Marathi words at their vowel signs."""
    rows = db.execute(
        "SELECT t.id AS transcript_id,t.recording_id,t.edited_text,r.title,r.created_at FROM transcripts t JOIN recordings r ON r.id = t.recording_id "
        "WHERE t.edited_text LIKE ? ESCAPE '\\' ORDER BY t.created_at DESC, t.rowid DESC LIMIT ?", (escape_like(query), limit),
    ).fetchall()
    results = []
    for row in rows:
        result = dict(row)
        text = result.pop("edited_text")
        at = max(text.lower().find(query.lower()), 0)
        start, end = max(at - SNIPPET_CONTEXT, 0), at + len(query) + SNIPPET_CONTEXT
        result["snippet"] = ("…" if start else "") + " ".join(text[start:end].split()) + ("…" if end < len(text) else "")
        segment = db.execute(
            "SELECT start_ms FROM transcript_segments WHERE transcript_id = ? AND COALESCE(edited_text,text) LIKE ? ESCAPE '\\' ORDER BY COALESCE(start_ms,0),sequence LIMIT 1",
            (row["transcript_id"], escape_like(query)),
        ).fetchone()
        result["start_ms"] = segment[0] if segment else None
        results.append(result)
    return results
