"""Speechmatics batch transcription. Verified facts and sources: docs/providers/speechmatics.md."""
from __future__ import annotations

import json
from typing import Any

from app.providers.base import FileTranscriptionRequest, ProviderCapabilities, TranscriptionResult, UploadLimits, Word, group_words, seconds_to_ms
from app.providers.http import HttpProvider, form_body, text_of

MODEL = "enhanced"


class SpeechmaticsProvider(HttpProvider):
    key = "speechmatics"
    name = "Speechmatics"
    model = MODEL
    base_url = "https://eu1.asr.api.speechmatics.com/v2"
    capabilities = ProviderCapabilities(
        file_transcription=True,
        streaming_transcription=False,
        diarization=True,
        word_timestamps=True,
        segment_timestamps=True,
        automatic_language_detection=True,
        supported_languages="provider-defined",
        supported_file_types=["flac", "mp3", "m4a", "ogg", "wav"],
        max_file_bytes=1_000_000_000,
        max_duration_seconds=None,
        supports_separate_channels=False,
    )
    limits = UploadLimits(max_bytes=200_000_000, max_part_ms=120 * 60_000, split_window_ms=5 * 60_000)

    def headers(self, secret: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {secret}"}

    async def validate_credentials(self, secret: str) -> None:
        await self.check_with(secret, "/jobs?limit=1")

    async def transcribe_file(self, secret: str, request: FileTranscriptionRequest) -> TranscriptionResult:
        config = json.dumps({"type": "transcription", "transcription_config": {
            "language": request.language or "auto", "model": MODEL, "diarization": "speaker" if request.diarize else "none"}})
        async with self.client(secret) as client:
            created = await self.send(
                client, "POST", "/jobs", audio=request.audio_path, make=form_body(request.audio_path, "data_file", {"config": config})
            )
            url = f"/jobs/{self.read(created, lambda body: text_of(body['id']))}"
            try:
                async for body in self.poll(client, url):
                    status = self.read(body, lambda reply: reply["job"]["status"])
                    if status == "done":
                        return self.read(await self.send(client, "GET", f"{url}/transcript?format=json-v2"), _parse)
                    if status != "running":
                        raise self.error("PROVIDER_REQUEST_REJECTED")
            finally:
                await self.discard(client, f"{url}?force=true")
        raise AssertionError("unreachable")


def _parse(body: Any) -> TranscriptionResult:
    words: list[Word] = []
    languages: list[str] = []
    for item in body["results"]:
        if item["type"] not in ("word", "punctuation"):
            continue
        best = item["alternatives"][0]
        if (language := best.get("language")) and language not in languages:
            languages.append(language)
        if item["type"] == "punctuation" and words and item.get("attaches_to", "previous") in ("previous", "both"):
            last = words.pop()
            words.append(Word(last.text + best["content"], last.start_ms, last.end_ms, last.speaker))
            continue
        speaker = best.get("speaker")  # "S1", "S2", or "UU" when unknown.
        words.append(Word(
            text_of(best["content"]), seconds_to_ms(item["start_time"]), seconds_to_ms(item["end_time"]),
            speaker.removeprefix("S") if speaker and speaker != "UU" else None,
        ))
    return TranscriptionResult(" ".join(word.text for word in words), languages, group_words(words))
