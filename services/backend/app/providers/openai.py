"""OpenAI file and live transcription. Verified facts and sources: docs/providers/openai.md."""
from __future__ import annotations

import asyncio
import base64
from array import array
from typing import Any

from websockets.asyncio.client import ClientConnection

from app.providers.base import FileTranscriptionRequest, LiveText, ProviderCapabilities, TranscriptionResult, UploadLimits
from app.providers.http import HttpProvider, form_body, text_of
from app.providers.live import LiveSession

MODEL = "gpt-transcribe"
LIVE_MODEL = "gpt-live-transcribe"
LIVE_RATE = 24_000
PROMPT_CHARACTERS = 200
BILLING_CODES = {
    "insufficient_quota", "credit_balance_exhausted", "organization_spend_limit_exceeded",
    "project_spend_limit_exceeded", "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded",
}


class OpenAIProvider(HttpProvider):
    key = "openai"
    name = "OpenAI"
    model = MODEL
    live_model = LIVE_MODEL
    live_sample_rate = LIVE_RATE
    base_url = "https://api.openai.com/v1"
    live_url = "wss://api.openai.com/v1/realtime?intent=transcription"
    capabilities = ProviderCapabilities(
        file_transcription=True,
        streaming_transcription=True,
        diarization=False,
        word_timestamps=False,
        segment_timestamps=False,
        automatic_language_detection=True,
        supported_languages="provider-defined",
        supported_file_types=["flac", "mp3", "mp4", "mpeg", "mpga", "m4a", "ogg", "wav", "webm"],
        max_file_bytes=25_000_000,
        max_duration_seconds=None,
        supports_separate_channels=False,
        live_languages="provider-defined",
    )
    # 24 MB is under the documented 25 MB whichever way a megabyte is counted.
    limits = UploadLimits(max_bytes=24_000_000, max_part_ms=20 * 60_000, split_window_ms=3 * 60_000)

    def headers(self, secret: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {secret}"}

    def classify(self, status: int, body: Any) -> str | None:
        error = body["error"]
        if error.get("code") in BILLING_CODES or error.get("type") == "insufficient_quota":
            return "PROVIDER_BILLING"
        if error.get("code") == "invalid_api_key":
            return "PROVIDER_CREDENTIALS_INVALID"
        if status == 400 and str(error.get("param") or "").startswith("language"):
            return "PROVIDER_LANGUAGE_REJECTED"
        return None

    async def validate_credentials(self, secret: str) -> None:
        await self.check_with(secret, f"/models/{MODEL}")

    async def transcribe_file(self, secret: str, request: FileTranscriptionRequest) -> TranscriptionResult:
        fields: dict[str, str | list[str]] = {"model": MODEL, "response_format": "json"}
        if request.language:
            fields["languages[]"] = [request.language]
        if request.previous_text:
            fields["prompt"] = request.previous_text[-PROMPT_CHARACTERS:]
        async with self.client(secret) as client:
            response = await self.send(
                client, "POST", "/audio/transcriptions", audio=request.audio_path, make=form_body(request.audio_path, "file", fields)
            )
        return self.read(response, lambda body: TranscriptionResult(
            text_of(body["text"]), [text_of(item["code"]) for item in body.get("languages") or []]
        ))

    async def open_stream(self, secret: str, language: str | None, diarize: bool = False) -> OpenAILiveSession:
        session = await OpenAILiveSession.open(self, self.live_url, self.headers(secret))
        transcription: dict[str, Any] = {"model": LIVE_MODEL}
        if language:
            transcription["languages"] = [language]
        await session.configure(transcription)
        return session


class OpenAILiveSession(LiveSession):
    """The service does not detect pauses for this model, so each turn is committed here."""

    QUIET_PEAK = 500
    MIN_TURN_MS = 3000
    PAUSE_MS = 500
    MAX_TURN_MS = 20_000
    MIN_COMMIT_MS = 100

    def __init__(self, provider: HttpProvider, socket: ClientConnection):
        super().__init__(provider, socket)
        self._position_ms = self._turn_start_ms = self._quiet_ms = 0
        self._heard_sound = False
        self._uncommitted: list[tuple[int, int]] = []  # Sent ranges whose item id is not known yet.
        self._ranges: dict[str, tuple[int, int]] = {}
        self._interim: dict[str, str] = {}
        self._waiting = 0
        self._settled = asyncio.Event()

    async def configure(self, transcription: dict[str, Any]) -> None:
        await self._send({"type": "session.update", "session": {"type": "transcription", "audio": {"input": {
            "format": {"type": "audio/pcm", "rate": LIVE_RATE}, "transcription": transcription, "turn_detection": None}}}})

    async def send_audio(self, pcm: bytes) -> None:
        samples = array("h", pcm)
        length = len(samples) * 1000 // LIVE_RATE
        loud = bool(samples) and max(max(samples), -min(samples)) > self.QUIET_PEAK
        self._heard_sound |= loud
        self._quiet_ms = 0 if loud else self._quiet_ms + length
        await self._send({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()})
        self._position_ms += length
        turn = self._position_ms - self._turn_start_ms
        if turn >= self.MAX_TURN_MS or (self._heard_sound and turn >= self.MIN_TURN_MS and self._quiet_ms >= self.PAUSE_MS):
            await self._commit()

    async def _commit(self) -> None:
        self._uncommitted.append((self._turn_start_ms, self._position_ms))
        self._waiting += 1
        self._turn_start_ms, self._heard_sound = self._position_ms, False
        await self._send({"type": "input_audio_buffer.commit"})

    async def finish(self) -> None:
        if self._heard_sound and self._position_ms - self._turn_start_ms >= self.MIN_COMMIT_MS:
            await self._commit()
        self._finishing = True
        if self._waiting > 0:
            await self._settled.wait()
        await self._socket.close()

    async def _translate(self, message: dict[str, Any]) -> LiveText | None:
        kind, item = message.get("type", ""), message.get("item_id", "")
        if kind == "input_audio_buffer.committed" and self._uncommitted:
            self._ranges[item] = self._uncommitted.pop(0)
        elif kind == "conversation.item.input_audio_transcription.delta":
            self._interim[item] = self._interim.get(item, "") + message.get("delta", "")
            return LiveText(self._interim[item], False)
        elif kind == "conversation.item.input_audio_transcription.completed":
            self._settle(item)
            return LiveText(text_of(message["transcript"]), True, *self._ranges.pop(item, (None, None)))
        elif kind == "conversation.item.input_audio_transcription.failed":
            self._settle(item)
            raise self._provider.error("PROVIDER_SERVER_ERROR")
        elif kind == "error":
            raise self._provider.error(self._provider.classify(0, message) or "PROVIDER_REQUEST_REJECTED")
        return None

    def _settle(self, item: str) -> None:
        self._interim.pop(item, None)
        self._waiting -= 1
        if self._finishing and self._waiting <= 0:
            self._settled.set()
