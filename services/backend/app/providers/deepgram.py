"""Deepgram file and live transcription. Verified facts and sources: docs/providers/deepgram.md."""
from __future__ import annotations

from itertools import groupby
from typing import Any
from urllib.parse import urlencode

from app.providers.base import (
    FileTranscriptionRequest, LiveText, ProviderCapabilities, TranscriptionResult, UploadLimits, Word, group_words, seconds_to_ms,
)
from app.providers.http import HttpProvider, raw_body, text_of
from app.providers.live import LiveSession

MODEL = "nova-3"
LANGUAGES = ["en", "hi", "mr", "bn", "gu", "kn", "ta", "te", "fr", "de", "es"]


class DeepgramProvider(HttpProvider):
    key = "deepgram"
    name = "Deepgram"
    model = MODEL
    live_model = MODEL
    base_url = "https://api.deepgram.com/v1"
    live_url = "wss://api.deepgram.com/v1/listen"
    capabilities = ProviderCapabilities(
        file_transcription=True,
        streaming_transcription=True,
        diarization=True,
        word_timestamps=True,
        segment_timestamps=True,
        automatic_language_detection=True,
        supported_languages=LANGUAGES,
        supported_file_types=["flac", "mp3", "m4a", "ogg", "wav"],
        max_file_bytes=None,
        max_duration_seconds=None,
        supports_separate_channels=False,
        live_languages=LANGUAGES,
        live_diarization=True,
    )
    limits = UploadLimits(max_bytes=200_000_000, max_part_ms=120 * 60_000, split_window_ms=5 * 60_000)

    def headers(self, secret: str) -> dict[str, str]:
        return {"Authorization": f"Token {secret}"}

    async def validate_credentials(self, secret: str) -> None:
        await self.check_with(secret, "/projects")

    async def transcribe_file(self, secret: str, request: FileTranscriptionRequest) -> TranscriptionResult:
        params = {"model": MODEL, "smart_format": "true", "language": request.language or "multi"}
        if request.diarize:
            params["diarize_model"] = "latest"
        async with self.client(secret) as client:
            response = await self.send(client, "POST", "/listen", audio=request.audio_path, make=raw_body(request.audio_path), params=params)
        return self.read(response, _parse)

    async def open_stream(self, secret: str, language: str | None, diarize: bool = False) -> DeepgramLiveSession:
        options = {
            "model": MODEL, "language": language or "multi", "encoding": "linear16", "sample_rate": self.live_sample_rate,
            "channels": 1, "interim_results": "true", "smart_format": "true", "endpointing": 300,
        }
        if diarize:
            options["diarize_model"] = "latest"
        return await DeepgramLiveSession.open(self, f"{self.live_url}?{urlencode(options)}", self.headers(secret))


def _parse(body: Any) -> TranscriptionResult:
    best = body["results"]["channels"][0]["alternatives"][0]
    return TranscriptionResult(text_of(best["transcript"]), [text_of(code) for code in best.get("languages") or []], group_words(_words(best)))


def _words(best: dict[str, Any]) -> list[Word]:
    return [
        Word(w.get("punctuated_word") or w["word"], seconds_to_ms(w["start"]), seconds_to_ms(w["end"]),
             str(w["speaker"] + 1) if w.get("speaker") is not None else None)
        for w in best.get("words") or []
    ]


class DeepgramLiveSession(LiveSession):
    async def keep_alive(self) -> None:
        await self._send({"type": "KeepAlive"})

    async def finish(self) -> None:
        """The service answers with the last results and then closes the connection."""
        self._finishing = True
        await self._send({"type": "CloseStream"})

    async def _translate(self, message: dict[str, Any]) -> LiveText | list[LiveText] | None:
        if message.get("type") == "Error":
            raise self._provider.error("PROVIDER_REQUEST_REJECTED")
        if message.get("type") != "Results":
            return None
        start = seconds_to_ms(message["start"])
        end = start + seconds_to_ms(message["duration"])
        best = message["channel"]["alternatives"][0]
        text = text_of(best["transcript"])
        if not message.get("is_final"):
            return LiveText(text, False, start, end)  # Speakers are still being decided.
        turns = [(speaker, list(words)) for speaker, words in groupby(_words(best), key=lambda word: word.speaker)]
        if len(turns) < 2:
            return LiveText(text, True, start, end, turns[0][0] if turns else None)
        return [LiveText(" ".join(w.text for w in words), True, words[0].start_ms, words[-1].end_ms, speaker) for speaker, words in turns]
