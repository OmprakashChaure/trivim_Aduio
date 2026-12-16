"""AssemblyAI file and live transcription. Verified facts and sources: docs/providers/assemblyai.md."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from app.providers.base import FileTranscriptionRequest, LiveText, ProviderCapabilities, TranscriptionResult, UploadLimits, Word, group_words
from app.providers.http import HttpProvider, raw_body, text_of
from app.providers.live import LiveSession

MODELS = ["assemblyai-stt-3-7", "universal-2"]  # The second is used for languages the first lacks.
LIVE_MODEL = "assemblyai-stt-3-7-realtime"


class AssemblyAIProvider(HttpProvider):
    key = "assemblyai"
    name = "AssemblyAI"
    model = MODELS[0]
    live_model = LIVE_MODEL
    base_url = "https://api.assemblyai.com/v2"
    live_url = "wss://streaming.assemblyai.com/v3/ws"
    capabilities = ProviderCapabilities(
        file_transcription=True,
        streaming_transcription=True,
        diarization=True,
        word_timestamps=True,
        segment_timestamps=True,
        automatic_language_detection=True,
        supported_languages="provider-defined",
        supported_file_types=["flac", "mp3", "m4a", "ogg", "wav"],
        max_file_bytes=None,
        max_duration_seconds=None,
        supports_separate_channels=False,
        live_languages=["en", "hi", "mr", "fr", "de", "es"],
    )
    limits = UploadLimits(max_bytes=200_000_000, max_part_ms=120 * 60_000, split_window_ms=5 * 60_000)

    def headers(self, secret: str) -> dict[str, str]:
        return {"Authorization": secret}

    async def validate_credentials(self, secret: str) -> None:
        await self.check_with(secret, "/transcript?limit=1")

    async def transcribe_file(self, secret: str, request: FileTranscriptionRequest) -> TranscriptionResult:
        async with self.client(secret) as client:
            upload = await self.send(client, "POST", "/upload", audio=request.audio_path, make=raw_body(request.audio_path))
            job: dict[str, Any] = {
                "audio_url": self.read(upload, lambda body: text_of(body["upload_url"])),
                "speech_models": MODELS,
                "speaker_labels": request.diarize,
            }
            job |= {"language_code": request.language} if request.language else {"language_detection": True}
            created = await self.send(client, "POST", "/transcript", json=job)
            url = f"/transcript/{self.read(created, lambda body: text_of(body['id']))}"
            try:
                async for body in self.poll(client, url):
                    if body.get("status") == "error":
                        raise self.error("PROVIDER_REQUEST_REJECTED")
                    if body.get("status") == "completed":
                        return self.read(body, _parse)
            finally:
                await self.discard(client, url)
        raise AssertionError("unreachable")

    async def open_stream(self, secret: str, language: str | None, diarize: bool = False) -> AssemblyAILiveSession:
        options = {"speech_model": LIVE_MODEL, "sample_rate": self.live_sample_rate, "encoding": "pcm_s16le"}
        if language:
            options["language_codes"] = language
        return await AssemblyAILiveSession.open(self, f"{self.live_url}?{urlencode(options)}", self.headers(secret))


def _parse(body: Any) -> TranscriptionResult:
    words = [Word(text_of(w["text"]), int(w["start"]), int(w["end"]), w.get("speaker")) for w in body.get("words") or []]
    language = body.get("language_code")
    return TranscriptionResult(text_of(body["text"] or ""), [text_of(language)] if language else [], group_words(words))


class AssemblyAILiveSession(LiveSession):
    async def finish(self) -> None:
        self._finishing = True
        await self._send({"type": "Terminate"})

    async def _translate(self, message: dict[str, Any]) -> LiveText | None:
        kind = message.get("type")
        if kind == "Termination":
            await self._socket.close()
        elif kind == "Error":
            raise self._provider.error("PROVIDER_REQUEST_REJECTED")
        elif kind == "Turn":
            words, final = message.get("words") or [], bool(message.get("end_of_turn"))
            # `transcript` holds only settled words until the turn ends.
            text = text_of(message["transcript"]) if final else " ".join(text_of(w["text"]) for w in words)
            return LiveText(text, final, int(words[0]["start"]) if words else None, int(words[-1]["end"]) if words else None)
        return None
