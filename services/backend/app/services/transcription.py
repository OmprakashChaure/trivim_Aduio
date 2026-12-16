"""Runs file transcription jobs in the background and records how each one ended."""
from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

from app.core.credentials import CredentialStore, CredentialStoreError
from app.media import MediaValidationError
from app.providers.base import ASRProvider, FileTranscriptionRequest, ProviderError, Segment, TranscriptionResult
from app.repositories import transcriptions as repo
from app.services.audio import prepare_audio

logger = logging.getLogger("trivim.transcription")
WORK_PREFIX = "transcribe-"
INTERRUPTED = ("INTERRUPTED", "Trivim closed before this transcription finished. If you try again, you may be charged twice for audio already sent.")


class TranscriptionService:
    def __init__(self, db: sqlite3.Connection, cache_dir: Path, credentials: CredentialStore, providers: list[ASRProvider]):
        self.credentials = credentials
        self.providers = {provider.key: provider for provider in providers}
        self._db = db
        self._cache_dir = cache_dir
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._one_at_a_time = asyncio.Lock()
        self._closing = False

    def recover(self) -> None:
        """Close jobs that a crash or forced exit left open, and remove their temporary audio."""
        for job_id in repo.active_job_ids(self._db):
            repo.finish_without_transcript(self._db, job_id, "failed", *INTERRUPTED)
        for leftover in self._cache_dir.glob(f"{WORK_PREFIX}*"):
            shutil.rmtree(leftover, ignore_errors=True)

    def start(self, recording: dict[str, Any], provider_key: str, language: str | None, diarize: bool = False) -> str:
        provider = self.providers[provider_key]
        job_id = repo.create_job(self._db, recording["id"], provider.key, provider.model, language)
        task = asyncio.create_task(self._run(job_id, recording, provider, language, diarize))
        self._tasks[job_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(job_id, None))
        return job_id

    async def cancel(self, job_id: str) -> None:
        if task := self._tasks.get(job_id):
            task.cancel()
            await asyncio.wait([task])
            # A task cancelled before its first step never reaches its own handler.
            job = repo.get_job(self._db, job_id)
            if job and job["status"] in repo.ACTIVE:
                repo.finish_without_transcript(self._db, job_id, "cancelled")

    async def close(self) -> None:
        self._closing = True
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)

    async def _run(self, job_id: str, recording: dict[str, Any], provider: ASRProvider, language: str | None, diarize: bool) -> None:
        work_dir = self._cache_dir / f"{WORK_PREFIX}{job_id}"
        try:
            async with self._one_at_a_time:
                work_dir.mkdir(parents=True)
                result = await self._transcribe(job_id, recording, provider, language, diarize, work_dir)
            repo.complete_job(self._db, job_id, result)
            logger.info("job=%s provider=%s model=%s completed", job_id, provider.key, provider.model)
        except asyncio.CancelledError:
            if self._closing:
                repo.finish_without_transcript(self._db, job_id, "failed", *INTERRUPTED)
            else:
                repo.finish_without_transcript(self._db, job_id, "cancelled")
        except (ProviderError, MediaValidationError) as error:
            logger.warning("job=%s provider=%s failed code=%s", job_id, provider.key, error.code)
            repo.finish_without_transcript(self._db, job_id, "failed", error.code, error.message)
        except CredentialStoreError:
            repo.finish_without_transcript(self._db, job_id, "failed", "CREDENTIAL_STORE_FAILED", "Windows Credential Manager could not be read.")
        except Exception:
            logger.exception("job=%s failed unexpectedly", job_id)
            repo.finish_without_transcript(self._db, job_id, "failed", "INTERNAL_ERROR", "Something went wrong in Trivim. Details are in the log.")
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    async def _transcribe(
        self, job_id: str, recording: dict[str, Any], provider: ASRProvider, language: str | None, diarize: bool, work_dir: Path
    ) -> TranscriptionResult:
        repo.set_running(self._db, job_id, "preparing")
        source = Path(recording["media_path"] or "")
        if not source.is_file():
            raise MediaValidationError("MEDIA_MISSING", "The media file for this recording is missing from your library folder.")
        parts = await prepare_audio(source, recording["duration_ms"], work_dir, provider.limits)
        secret = self.credentials.get(provider.key)
        if secret is None:
            raise ProviderError("PROVIDER_NOT_CONFIGURED", f"Add your {provider.name} key in Providers first.")
        texts: list[str] = []
        languages: list[str] = []
        segments: list[Segment] = []
        for index, part in enumerate(parts):
            # Progress is only known when there is more than one part to count.
            repo.set_running(self._db, job_id, "transcribing", index / len(parts) if len(parts) > 1 else None)
            result = await provider.transcribe_file(secret, FileTranscriptionRequest(part.path, language, texts[-1] if texts else "", diarize))
            if result.text:
                texts.append(result.text)
            # Speakers are numbered afresh in each part, so their labels only mean something in an unsplit recording.
            segments += [
                replace(s, start_ms=_shift(s.start_ms, part.start_ms), end_ms=_shift(s.end_ms, part.start_ms), speaker=s.speaker if len(parts) == 1 else None)
                for s in result.segments
            ]
            languages += [code for code in result.languages if code not in languages]
        if not texts:
            raise ProviderError("EMPTY_TRANSCRIPT", f"{provider.name} found no speech in this recording, so there is no transcript to save.")
        return TranscriptionResult(" ".join(texts), languages, segments)


def _shift(time_ms: int | None, part_start_ms: int) -> int | None:
    return None if time_ms is None else time_ms + part_start_ms
