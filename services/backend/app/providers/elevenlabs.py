"""ElevenLabs file transcription. Verified facts and sources: docs/providers/elevenlabs.md."""
from __future__ import annotations

from typing import Any

from app.providers.base import FileTranscriptionRequest, ProviderCapabilities, TranscriptionResult, UploadLimits, Word, group_words, seconds_to_ms
from app.providers.http import HttpProvider, form_body, text_of

MODEL = "scribe_v3"
ERRORS = {
    "insufficient_credits": "PROVIDER_BILLING", "quota_exceeded": "PROVIDER_BILLING",
    "invalid_api_key": "PROVIDER_CREDENTIALS_INVALID", "missing_permissions": "PROVIDER_ACCESS_DENIED",
}


class ElevenLabsProvider(HttpProvider):
    key = "elevenlabs"
    name = "ElevenLabs"
    model = MODEL
    base_url = "https://api.elevenlabs.io/v1"
    capabilities = ProviderCapabilities(
        file_transcription=True,
        streaming_transcription=False,
        diarization=True,
        word_timestamps=True,
        segment_timestamps=True,
        automatic_language_detection=True,
        supported_languages="provider-defined",
        supported_file_types=["flac", "mp3", "m4a", "ogg", "wav"],
        max_file_bytes=5_000_000_000,
        max_duration_seconds=None,
        supports_separate_channels=False,
    )
    limits = UploadLimits(max_bytes=200_000_000, max_part_ms=120 * 60_000, split_window_ms=5 * 60_000)

    def headers(self, secret: str) -> dict[str, str]:
        return {"xi-api-key": secret}

    def classify(self, status: int, body: Any) -> str | None:
        return ERRORS.get(body["detail"].get("code")) or ERRORS.get(body["detail"].get("status"))

    async def validate_credentials(self, secret: str) -> None:
        await self.check_with(secret, "/models")

    async def transcribe_file(self, secret: str, request: FileTranscriptionRequest) -> TranscriptionResult:
        fields = {"model_id": MODEL, "timestamps_granularity": "word", "tag_audio_events": "false", "diarize": str(request.diarize).lower()}
        if request.language:
            fields["language_code"] = request.language
        async with self.client(secret) as client:
            response = await self.send(
                client, "POST", "/speech-to-text", audio=request.audio_path, make=form_body(request.audio_path, "file", fields)
            )
        return self.read(response, _parse)


def _parse(body: Any) -> TranscriptionResult:
    numbers: dict[str, str] = {}  # The service's own labels look like "speaker_0".
    words = []
    for word in body["words"]:
        if word["type"] != "word" or word.get("start") is None or word.get("end") is None:
            continue
        label = word.get("speaker_id")
        speaker = numbers.setdefault(label, str(len(numbers) + 1)) if label else None
        words.append(Word(text_of(word["text"]), seconds_to_ms(word["start"]), seconds_to_ms(word["end"]), speaker))
    language = body.get("language_code")
    return TranscriptionResult(text_of(body["text"]), [text_of(language)] if language else [], group_words(words))
