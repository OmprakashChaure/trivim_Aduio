"""Reading, correcting, searching, exporting and deleting transcripts."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.core.errors import fail
from app.exports import ExportError, ExportOptions, export_transcript
from app.repositories import recordings as recordings_repo
from app.repositories import transcriptions as jobs_repo
from app.repositories import transcripts as repo

MAX_TEXT = 5_000_000


class SegmentEdit(BaseModel):
    id: str
    text: str = Field(max_length=100_000)


class EditRequest(BaseModel, extra="forbid"):
    revision: int
    text: str = Field("", max_length=MAX_TEXT)
    segments: list[SegmentEdit] = []


class RestoreRequest(BaseModel):
    revision: int
    restore: int


class ExportRequest(BaseModel):
    format: Literal["txt", "docx", "pdf", "srt", "vtt"]
    path: str = Field(min_length=1, max_length=32768)
    timestamps: bool = False
    speakers: bool = True


def create_router(db: sqlite3.Connection) -> APIRouter:
    router = APIRouter(prefix="/api/v1/transcripts")

    def transcript_or_404(transcript_id: str) -> dict:
        transcript = repo.get(db, transcript_id)
        if transcript is None:
            raise fail(404, "TRANSCRIPT_NOT_FOUND", "This transcript no longer exists.")
        return transcript

    def editable(transcript_id: str) -> dict:
        transcript = transcript_or_404(transcript_id)
        job = jobs_repo.get_job(db, transcript["job_id"]) if transcript["job_id"] else None
        if job and job["status"] in jobs_repo.ACTIVE:
            raise fail(409, "CAPTURE_ACTIVE", "This transcript is still being recorded. Stop the recording first.")
        return transcript

    conflict = ("TRANSCRIPT_CHANGED", "This transcript was changed since you opened it. Reload it before saving.")

    @router.get("/search")
    async def search(q: str = Query(min_length=1, max_length=200), limit: int = Query(50, ge=1, le=200)):
        return repo.search(db, q.strip(), limit) if q.strip() else []

    @router.get("/{transcript_id}")
    async def get_transcript(transcript_id: str):
        return transcript_or_404(transcript_id)

    @router.put("/{transcript_id}")
    async def save_transcript(transcript_id: str, payload: EditRequest):
        known = {segment["id"] for segment in editable(transcript_id)["segments"]}
        edits = {segment.id: segment.text.strip() for segment in payload.segments}
        if bool(known) != bool(edits) or not edits.keys() <= known:
            raise fail(422, "INVALID_REQUEST", "The edited text does not match this transcript.")
        try:
            repo.save_edit(db, transcript_id, payload.revision, payload.text, edits)
        except repo.RevisionConflict:
            raise fail(409, *conflict) from None
        return repo.get(db, transcript_id)

    @router.get("/{transcript_id}/revisions")
    async def list_revisions(transcript_id: str):
        transcript_or_404(transcript_id)
        return repo.revisions(db, transcript_id)

    @router.post("/{transcript_id}/restore")
    async def restore(transcript_id: str, payload: RestoreRequest):
        editable(transcript_id)
        try:
            found = repo.restore(db, transcript_id, payload.revision, payload.restore)
        except repo.RevisionConflict:
            raise fail(409, *conflict) from None
        if not found:
            raise fail(404, "REVISION_NOT_FOUND", "That version no longer exists.")
        return repo.get(db, transcript_id)

    @router.delete("/{transcript_id}", status_code=204)
    async def delete_transcript(transcript_id: str):
        editable(transcript_id)
        repo.delete(db, transcript_id)

    @router.post("/{transcript_id}/export")
    async def export(transcript_id: str, payload: ExportRequest):
        transcript = transcript_or_404(transcript_id)
        recording = recordings_repo.get_recording(db, transcript["recording_id"])
        try:
            omitted = await run_in_threadpool(
                export_transcript, recording, transcript, payload.format, Path(payload.path), ExportOptions(payload.timestamps, payload.speakers))
        except ExportError as error:
            raise fail(422, error.code, error.message) from None
        return {"path": payload.path, "omitted_segments": omitted}

    return router
