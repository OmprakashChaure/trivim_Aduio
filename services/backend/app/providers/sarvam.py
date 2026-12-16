"""Sarvam AI file transcription. Verified facts and sources: docs/providers/sarvam.md."""
from __future__ import annotations

from typing import Any

from app.providers.base import FileTranscriptionRequest, ProviderCapabilities, TranscriptionResult, UploadLimits, Word, group_words, seconds_to_ms
from app.providers.http import HttpProvider, form_body, text_of

MODEL = "saaras:v4"
ERRORS = {"invalid_api_key_error": "PROVIDER_CREDENTIALS_INVALID", "insufficient_quota_error": "PROVIDER_BILLING"}


class SarvamProvider(HttpProvider):
    key = "sarvam"
    name = "Sarvam AI"
    model = MODEL
    base_url = "https://api.sarvam.ai"
    credential_testable = False  # No request is documented that checks a key without using credit.
    capabilities = ProviderCapabilities(
        file_transcription=True,
        streaming_transcription=False,
        diarization=False,
        word_timestamps=True,
        segment_timestamps=True,
        automatic_language_detection=True,
        supported_languages=["en", "hi", "mr", "bn", "gu", "kn", "ta", "te"],
        supported_file_types=["flac", "mp3", "m4a", "ogg", "wav"],
        max_file_bytes=None,
        max_duration_seconds=30,
        supports_separate_channels=False,
    )
    limits = UploadLimits(max_bytes=24_000_000, max_part_ms=28_000, split_window_ms=12_000)

    def headers(self, secret: str) -> dict[str, str]:
        return {"api-subscription-key": secret}

    def classify(self, status: int, body: Any) -> str | None:
        return ERRORS.get(body["error"].get("code"))

    async def validate_credentials(self, secret: str) -> None:
        raise NotImplementedError

    async def transcribe_file(self, secret: str, request: FileTranscriptionRequest) -> TranscriptionResult:
        fields = {
            "model": MODEL, "mode": "transcribe", "timestamp_granularity": "word",
            "language_code": f"{request.language}-IN" if request.language else "unknown",
        }
        async with self.client(secret) as client:
            response = await self.send(
                client, "POST", "/speech-to-text", audio=request.audio_path, make=form_body(request.audio_path, "file", fields)
            )
        return self.read(response, _parse)


def _parse(body: Any) -> TranscriptionResult:
    words = [Word(text_of(w["text"]), seconds_to_ms(w["start"]), seconds_to_ms(w["end"])) for w in body.get("words") or []]
    language = body.get("language_code")
    return TranscriptionResult(text_of(body["transcript"]), [text_of(language).split("-")[0]] if language else [], group_words(words))
