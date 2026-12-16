"""Library, import, playback and deletion endpoints."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.core.errors import fail
from app.media import SUPPORTED_EXTENSIONS, MediaValidationError, copy_to_library, probe_media, remove_from_library
from app.repositories import recordings as repo
from app.repositories import transcriptions as jobs_repo
from app.repositories import transcripts as transcripts_repo
from app.services.playback import PlaybackService

MEDIA_TYPES = {
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".flac": "audio/flac", ".aac": "audio/aac",
    ".ogg": "audio/ogg", ".mp4": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm",
}


class ImportRequest(BaseModel):
    path: str = Field(min_length=1, max_length=32768)


def create_router(db: sqlite3.Connection, media_dir: Path, playback: PlaybackService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/recordings")

    @router.get("")
    async def list_recordings(
        q: str = Query("", max_length=200),
        source: Literal["file", "microphone", "system", "combined"] | None = None,
        status: str | None = Query(None, max_length=40),
        provider: str | None = Query(None, max_length=40),
        since: str | None = Query(None, pattern=r"^\d{4}-\d\d-\d\d"),
        sort: Literal["newest", "oldest", "title", "longest"] = "newest",
        limit: int = Query(200, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ):
        return repo.list_recordings(
            db, query=q.strip(), source_type=source, status=status, provider=provider, since=since, sort=sort, limit=limit, offset=offset)

    @router.get("/summary")
    async def recordings_summary():
        return repo.library_summary(db)

    def recording_or_404(recording_id: str) -> dict:
        recording = repo.get_recording(db, recording_id)
        if recording is None:
            raise fail(404, "RECORDING_NOT_FOUND", "This recording is no longer in your library.")
        return recording

    def refuse_if_busy(recording: dict) -> None:
        if recording["status"] == "recording":
            raise fail(409, "CAPTURE_ACTIVE", "This recording is still running. Stop it first.")
        if jobs_repo.has_active_job(db, recording["id"]):
            raise fail(409, "TRANSCRIPTION_ACTIVE", "This recording is being transcribed. Cancel the transcription first.")

    @router.get("/{recording_id}")
    async def get_recording(recording_id: str):
        recording = recording_or_404(recording_id)
        media = Path(recording["media_path"]) if recording["media_path"] else None
        recording["media_available"] = media is not None and media.is_file()
        recording["size_bytes"] = sum(p.stat().st_size for path in repo.media_paths(db, recording) if (p := Path(path)).is_file()) if recording["media_available"] else None
        recording["tracks"] = repo.tracks(db, recording_id)
        recording["job"] = jobs_repo.latest_job(db, recording_id)
        recording["transcript"] = transcripts_repo.latest(db, recording_id)
        recording["transcripts"] = transcripts_repo.for_recording(db, recording_id)
        return recording

    async def remove_files(recording: dict) -> None:
        playback.forget(recording["id"])
        # Files go first: if one is locked the library entry survives and the user can retry.
        try:
            for path in repo.media_paths(db, recording):
                await run_in_threadpool(remove_from_library, Path(path), media_dir)
        except MediaValidationError as error:
            raise fail(409, error.code, error.message, True) from None

    @router.delete("/{recording_id}", status_code=204)
    async def delete_recording(recording_id: str):
        recording = recording_or_404(recording_id)
        refuse_if_busy(recording)
        await remove_files(recording)
        repo.delete_recording(db, recording_id)

    @router.delete("/{recording_id}/media", status_code=204)
    async def delete_media(recording_id: str):
        """Remove the sound and keep the transcripts."""
        recording = recording_or_404(recording_id)
        refuse_if_busy(recording)
        await remove_files(recording)
        repo.forget_media(db, recording_id)

    @router.post("/{recording_id}/playback")
    async def open_playback(recording_id: str, converted: bool = False):
        recording = recording_or_404(recording_id)
        path = Path(recording["media_path"] or "")
        if not path.is_file():
            raise fail(404, "MEDIA_MISSING", "The media file for this recording is missing from your library folder.")
        if converted:
            try:
                path = await playback.converted(recording_id, path)
            except MediaValidationError as error:
                raise fail(422, error.code, error.message) from None
        return {"path": f"/playback/{playback.ticket(recording_id, path)}"}

    @router.post("/import")
    async def import_recording(payload: ImportRequest):
        try:
            source = Path(payload.path).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            raise fail(422, "MEDIA_NOT_FOUND", "The selected media file could not be found.") from None
        if not source.is_file():
            raise fail(422, "MEDIA_NOT_A_FILE", "Choose a readable audio or video file.")
        if source.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise fail(422, "MEDIA_UNSUPPORTED_EXTENSION", "Choose MP3, WAV, M4A, FLAC, AAC, OGG, MP4, MOV, or WEBM media.")
        try:
            info = await run_in_threadpool(probe_media, source)
        except MediaValidationError as error:
            raise fail(503 if error.code == "FFPROBE_UNAVAILABLE" else 422, error.code, error.message) from None
        recording_id, title = str(uuid4()), source.stem[:240]
        try:
            destination = await run_in_threadpool(copy_to_library, source, media_dir, recording_id)
        except MediaValidationError as error:
            raise fail(507 if error.code == "DISK_FULL" else 500, error.code, error.message, True) from None
        try:
            repo.create_recording(
                db, recording_id, title=title, source_type="file", status="imported", original_filename=source.name, media_path=str(destination),
                duration_ms=info.duration_ms, metadata={"audio_codec": info.audio_codec, "channels": info.channels, "sample_rate": info.sample_rate},
            )
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        return {"recording_id": recording_id, "title": title, "status": "imported", "duration_ms": info.duration_ms}

    return router


def create_playback_router(playback: PlaybackService) -> APIRouter:
    """Outside the session-token check: the ticket in the address takes its place."""
    router = APIRouter()

    @router.get("/playback/{ticket}")
    async def play(ticket: str):
        path = playback.path_for(ticket)
        if path is None or not path.is_file():
            raise fail(404, "PLAYBACK_EXPIRED", "Open the recording again to play it.")
        return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix.lower()), headers={"Cache-Control": "no-store"})

    return router
