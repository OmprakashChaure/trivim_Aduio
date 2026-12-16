"""Provider and transcription job endpoints."""
from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool

from app.core.credentials import CredentialStoreError
from app.core.errors import fail
from app.providers.base import ASRProvider, ProviderError
from app.repositories import recordings as recordings_repo
from app.repositories import transcriptions as repo
from app.services.transcription import TranscriptionService


class CredentialRequest(BaseModel):
    api_key: SecretStr


class TranscribeRequest(BaseModel):
    provider: str
    # The user must agree to each upload, so there is no default.
    upload_confirmed: Literal[True]
    language: str | None = Field(None, pattern=r"^[a-z]{2,3}(-[a-z]{2})?$")
    diarize: bool = False


def create_router(db: sqlite3.Connection, service: TranscriptionService) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    def provider_or_404(key: str) -> ASRProvider:
        if key not in service.providers:
            raise fail(404, "PROVIDER_UNKNOWN", "This provider is not available.")
        return service.providers[key]

    async def vault(operation, *args):
        try:
            return await run_in_threadpool(operation, *args)
        except CredentialStoreError:
            raise fail(500, "CREDENTIAL_STORE_FAILED", "Windows Credential Manager could not complete the request.") from None

    @router.get("/providers")
    async def list_providers():
        return [
            {"key": p.key, "name": p.name, "model": p.model, "live_model": p.live_model, "credential_label": p.credential_label,
             "credential_testable": p.credential_testable, "configured": await vault(service.credentials.exists, p.key), "capabilities": asdict(p.capabilities)}
            for p in service.providers.values()
        ]

    @router.put("/providers/{key}/credentials")
    async def save_credentials(key: str, payload: CredentialRequest):
        provider = provider_or_404(key)
        try:
            secret = provider.check_credential(payload.api_key.get_secret_value())
        except ProviderError as error:
            raise fail(422, error.code, error.message) from None
        await vault(service.credentials.set, key, secret)
        return {"configured": True}

    @router.delete("/providers/{key}/credentials", status_code=204)
    async def delete_credentials(key: str):
        provider_or_404(key)
        await vault(service.credentials.delete, key)

    @router.post("/providers/{key}/test")
    async def test_connection(key: str):
        provider = provider_or_404(key)
        if not provider.credential_testable:
            raise fail(409, "PROVIDER_NOT_TESTABLE", f"{provider.name} offers no free way to check a key. Transcribe a short file to find out.")
        secret = await vault(service.credentials.get, key)
        if secret is None:
            raise fail(409, "PROVIDER_NOT_CONFIGURED", f"Add your {provider.name} key first.")
        try:
            await provider.validate_credentials(secret)
        except ProviderError as error:
            # 502, not the provider's own status: a 401 here would mean our session token was wrong.
            raise fail(502, error.code, error.message, error.retryable) from None
        return {"ok": True}

    @router.post("/recordings/{recording_id}/transcribe", status_code=202)
    async def transcribe(recording_id: str, payload: TranscribeRequest):
        provider = provider_or_404(payload.provider)
        offered = provider.capabilities
        if payload.language and isinstance(offered.supported_languages, list) and payload.language not in offered.supported_languages:
            raise fail(422, "PROVIDER_LANGUAGE_REJECTED", f"{provider.name} does not accept the chosen language. Use automatic detection instead.")
        if payload.diarize and not offered.diarization:
            raise fail(422, "PROVIDER_NO_SPEAKERS", f"{provider.name} cannot label speakers.")
        recording = recordings_repo.get_recording(db, recording_id)
        if recording is None:
            raise fail(404, "RECORDING_NOT_FOUND", "This recording is no longer in your library.")
        if not await vault(service.credentials.exists, provider.key):
            raise fail(409, "PROVIDER_NOT_CONFIGURED", f"Add your {provider.name} key in Providers first.")
        if not recording["media_path"]:
            raise fail(409, "MEDIA_DELETED", "The audio for this recording has been deleted, so it cannot be transcribed.")
        if recording["status"] == "recording" or repo.has_active_job(db, recording_id):
            raise fail(409, "TRANSCRIPTION_ACTIVE", "This recording is already being transcribed.")
        return repo.get_job(db, service.start(recording, provider.key, payload.language, payload.diarize))

    def job_or_404(job_id: str) -> dict:
        job = repo.get_job(db, job_id)
        if job is None:
            raise fail(404, "JOB_NOT_FOUND", "This transcription no longer exists.")
        return job

    @router.get("/jobs/{job_id}")
    async def get_job(job_id: str):
        return job_or_404(job_id)

    @router.post("/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str):
        job_or_404(job_id)
        await service.cancel(job_id)
        return job_or_404(job_id)

    return router
