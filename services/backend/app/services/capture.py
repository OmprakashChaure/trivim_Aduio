"""Live capture from start to saved recording, including repair after a crash."""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from app.capture.audio import repair_wav
from app.capture.devices import AudioSystem, CaptureError, Source, silence_advice
from app.capture.microphone_test import MicrophoneTest
from app.capture.recorder import MIN_FREE_BYTES, Recorder
from app.core.credentials import CredentialStoreError
from app.domain.transcripts import SOURCE_LABELS
from app.media import MediaValidationError
from app.providers.base import ASRProvider, LiveText, ProviderError
from app.repositories import recordings as recordings_repo
from app.repositories import transcriptions as jobs_repo
from app.repositories import transcripts as transcripts_repo
from app.services.audio import run_tool
from app.services.live import LiveTranscriber
from app.services.transcription import TranscriptionService

logger = logging.getLogger("trivim.capture")

MODES: dict[str, list[Source]] = {"microphone": ["microphone"], "system": ["system"], "combined": ["microphone", "system"]}
TITLES = {"microphone": "Microphone recording", "system": "System audio recording", "combined": "Microphone and system audio"}
WORKING_SUFFIX = ".capture.wav"
EVENT_BACKLOG = 500


@dataclass(slots=True)
class Capture:
    id: str
    title: str
    mode: str
    recorder: Recorder
    metadata: dict[str, Any]
    provider_name: str | None = None
    job_id: str | None = None
    transcribers: dict[Source, LiveTranscriber] = field(default_factory=dict)
    listeners: set[asyncio.Queue[dict[str, Any]]] = field(default_factory=set)
    event_number: int = 0
    paused: bool = False
    ending: asyncio.Task[None] | None = None


class _Bridge:
    """Carries recorder events from its thread to the event loop."""

    def __init__(self, service: CaptureService, loop: asyncio.AbstractEventLoop):
        self._service, self._loop = service, loop

    def _pass_on(self, handler: Callable[..., None], *args: Any) -> None:
        try:
            self._loop.call_soon_threadsafe(handler, *args)
        except RuntimeError:
            pass  # The app is closing.

    def live_audio(self, source: Source, position_ms: int, pcm: bytes) -> None:
        self._pass_on(self._service._on_audio, source, position_ms, pcm)

    def levels(self, levels: dict[str, float], elapsed_ms: int, microphone_problem: str | None) -> None:
        self._pass_on(self._service._on_levels, levels, elapsed_ms, microphone_problem)

    def warning(self, code: str, message: str) -> None:
        self._pass_on(self._service._on_warning, code, message)

    def ended(self, reason: str | None) -> None:
        if reason:
            self._pass_on(self._service._on_stopped_early, reason)


class CaptureService:
    def __init__(
        self, db: sqlite3.Connection, media_dir: Path, transcription: TranscriptionService, audio_system: Callable[[], AudioSystem]
    ):
        self._db, self._media_dir, self._transcription = db, media_dir, transcription
        self.audio_system = audio_system
        self.current: Capture | None = None
        self._starting = asyncio.Lock()
        self._test: MicrophoneTest | None = None

    @property
    def providers(self) -> dict[str, ASRProvider]:
        return self._transcription.providers

    # Control

    async def start(
        self, mode: str, devices: dict[Source, str | None], provider_key: str | None, language: str | None, diarize: bool = False
    ) -> dict[str, Any]:
        async with self._starting:
            if self.current:
                raise CaptureError("CAPTURE_ACTIVE", "A recording is already running. Stop it first.")
            await self._end_test()
            if shutil.disk_usage(self._media_dir).free < 2 * MIN_FREE_BYTES:
                raise CaptureError("DISK_FULL", f"There is not enough free space in {self._media_dir} to record.")
            provider = self.providers[provider_key] if provider_key else None
            secret = None
            if provider:
                try:
                    secret = await run_in_threadpool(self._transcription.credentials.get, provider.key)
                except CredentialStoreError:
                    raise CaptureError("CREDENTIAL_STORE_FAILED", "Windows Credential Manager could not be read.") from None
                if secret is None:
                    raise CaptureError("PROVIDER_NOT_CONFIGURED", f"Add your {provider.name} key in Providers first, or record without live text.")
            now, recording_id = datetime.now(), str(uuid4())
            title = f"{TITLES[mode]} {now.day} {now:%B %Y, %H:%M}"
            recorder = Recorder(
                {source: devices.get(source) for source in MODES[mode]}, self._media_dir, recording_id,
                provider.live_sample_rate if provider else None, _Bridge(self, asyncio.get_running_loop()), self.audio_system,
            )
            recordings_repo.create_recording(self._db, recording_id, title=title, source_type=mode, status="recording", metadata={})
            capture = self.current = Capture(recording_id, title, mode, recorder, {})
            try:
                await run_in_threadpool(recorder.open)
            except CaptureError:
                self.current = None
                recordings_repo.delete_recording(self._db, recording_id)
                raise
            capture.metadata["devices"] = {track.device.source: track.device.id for track in recorder.tracks}
            if provider and secret:
                capture.provider_name = provider.name
                capture.job_id = jobs_repo.create_live_job(self._db, recording_id, provider.key, provider.live_model or provider.model, language)
                for source in MODES[mode]:
                    transcriber = LiveTranscriber(
                        provider, secret, language, lambda text, s=source: self._on_text(s, text), self._on_warning, diarize)
                    capture.transcribers[source] = transcriber
                    transcriber.start()
            logger.info("capture=%s mode=%s provider=%s started", recording_id, mode, provider_key)
            self._publish("capture.started", **self.describe())
            return self.describe()

    async def start_microphone_test(self, microphone: str | None) -> dict[str, Any]:
        async with self._starting:
            if self.current:
                raise CaptureError("CAPTURE_ACTIVE", "A recording is running. Its level meter shows the microphone.")
            await self._end_test()
            test = MicrophoneTest(microphone, self.audio_system)
            await run_in_threadpool(test.open)
            self._test = test
            return test.report()

    def microphone_test(self) -> dict[str, Any]:
        if self._test is None:
            raise CaptureError("MICROPHONE_TEST_ENDED", "The microphone test has ended.")
        return self._test.report()

    async def stop_microphone_test(self) -> dict[str, Any]:
        async with self._starting:
            return await self._end_test() or self.microphone_test()

    async def _end_test(self) -> dict[str, Any] | None:
        test, self._test = self._test, None
        return await run_in_threadpool(test.finish) if test else None

    def describe(self) -> dict[str, Any]:
        capture = self._active()
        return {
            "recording_id": capture.id, "title": capture.title, "mode": capture.mode, "paused": capture.paused, "stopping": capture.ending is not None,
            "elapsed_ms": capture.recorder.elapsed_ms, "devices": capture.metadata.get("devices", {}), "provider": capture.provider_name,
        }

    def _active(self, recording_id: str | None = None) -> Capture:
        if self.current is None or (recording_id and self.current.id != recording_id):
            raise CaptureError("CAPTURE_NOT_ACTIVE", "This recording has already ended.")
        return self.current

    def set_paused(self, recording_id: str, paused: bool) -> dict[str, Any]:
        capture = self._active(recording_id)
        if capture.ending is None and capture.paused != paused:
            capture.paused = paused
            capture.recorder.set_paused(paused)
            self._publish("capture.paused" if paused else "capture.resumed", elapsed_ms=capture.recorder.elapsed_ms)
        return self.describe()

    async def stop(self, recording_id: str) -> None:
        """Returns once the recording is saved. Safe to call twice."""
        await asyncio.shield(self._end(self._active(recording_id)))

    def _end(self, capture: Capture, reason: str | None = None) -> asyncio.Task[None]:
        if capture.ending is None:
            capture.ending = asyncio.create_task(self._finish(capture, reason))
        return capture.ending

    async def close(self) -> None:
        """The app is exiting: keep the audio, and leave conversion to the next start if there is no time."""
        await self._end_test()
        if self.current:
            await asyncio.wait([self._end(self.current)], timeout=12)

    # Ending

    async def _finish(self, capture: Capture, reason: str | None) -> None:
        try:
            await run_in_threadpool(capture.recorder.finish)
            await asyncio.gather(*(transcriber.finish() for transcriber in capture.transcribers.values()))
            if capture.recorder.gaps:
                capture.metadata["gaps"] = capture.recorder.gaps
            if reason:
                capture.metadata["stopped_early"] = reason
            for device in capture.recorder.silent_devices:
                # With both sources on, a computer that plays nothing is ordinary.
                if device.source == "microphone" or capture.mode == "system":
                    missing = "the microphone" if device.source == "microphone" else "this computer"
                    warning = f"This recording has no sound from {missing}. {silence_advice(device)}"
                    capture.metadata.setdefault("warnings", []).append(warning)
                    reason = reason or warning
            self._finish_job(capture)
            files = {track.device.source: track.writer.path for track in capture.recorder.tracks}
            await self._save_audio(capture.id, files, capture.metadata)
            logger.info("capture=%s saved", capture.id)
        except Exception:
            logger.exception("capture=%s could not be finished", capture.id)
            reason = "The recording stopped, but it could not be fully processed. Trivim will try again the next time it starts."
        finally:
            for transcriber in capture.transcribers.values():
                await transcriber.cancel()
            self.current = None
            self._publish_to(capture, "capture.stopped", reason=reason)

    def _finish_job(self, capture: Capture) -> None:
        if not capture.job_id:
            return
        error = next((t.error for t in capture.transcribers.values() if t.error), None)
        has_text = transcripts_repo.latest(self._db, capture.id) is not None
        if error is None and not has_text:
            error = ProviderError("EMPTY_TRANSCRIPT", f"{capture.provider_name} found no speech in this recording, so there is no transcript to save.")
        if error:
            jobs_repo.finish_without_transcript(self._db, capture.job_id, "failed", error.code, error.message)
        else:
            jobs_repo.complete_live_job(self._db, capture.job_id)

    async def _save_audio(self, recording_id: str, files: dict[Source, Path], metadata: dict[str, Any]) -> None:
        """Compress each track without loss and, for two sources, add a mixed copy for playback."""
        tracks: list[dict[str, Any]] = []
        for source, wav in files.items():
            details = await run_in_threadpool(repair_wav, wav)
            if details is None:
                continue
            duration, rate, channels = details
            flac = self._media_dir / f"{recording_id}-{source}.flac"
            try:
                await run_tool("ffmpeg", "-v", "error", "-y", "-i", str(wav), "-c:a", "flac", str(flac), timeout=1800)
                saved = flac
            except MediaValidationError as error:
                logger.warning("capture=%s kept as WAV code=%s", recording_id, error.code)
                flac.unlink(missing_ok=True)
                saved = self._media_dir / f"{recording_id}-{source}.wav"
                shutil.copyfile(wav, saved)
            tracks.append({"source_type": source, "media_path": str(saved), "sample_rate": rate, "channels": channels, "duration_ms": duration, "codec": saved.suffix[1:]})
        if not tracks:
            recordings_repo.set_status(self._db, recording_id, "recording_failed")
            return
        playback = tracks[0]["media_path"]
        if len(tracks) == 2:
            mixed = self._media_dir / f"{recording_id}-mixed.flac"
            try:
                await run_tool(
                    "ffmpeg", "-v", "error", "-y", "-i", tracks[0]["media_path"], "-i", tracks[1]["media_path"],
                    "-filter_complex", "[0:a]aformat=channel_layouts=mono[a];[1:a]aformat=channel_layouts=mono[b];[a][b]amix=inputs=2:normalize=0,alimiter=limit=0.97:level=0",
                    "-ar", "48000", "-ac", "1", "-c:a", "flac", str(mixed), timeout=1800,
                )
                playback = str(mixed)
                tracks.append({"source_type": "mixed", "media_path": playback, "sample_rate": 48000, "channels": 1, "duration_ms": max(t["duration_ms"] for t in tracks), "codec": "flac"})
            except MediaValidationError as error:
                logger.warning("capture=%s has no mixed copy code=%s", recording_id, error.code)
                mixed.unlink(missing_ok=True)
        recordings_repo.save_captured_audio(self._db, recording_id, playback, max(t["duration_ms"] for t in tracks), tracks, metadata)
        # Only now is nothing lost by removing the working files.
        for wav in files.values():
            wav.unlink(missing_ok=True)

    async def recover(self) -> None:
        """Finish recordings that a crash, power loss or forced exit left half-way."""
        unfinished: dict[str, dict[Source, Path]] = {recording_id: {} for recording_id in recordings_repo.unfinished_captures(self._db)}
        for wav in sorted(self._media_dir.glob(f"*{WORKING_SUFFIX}")):
            recording_id, _, source = wav.name.removesuffix(WORKING_SUFFIX).rpartition("-")
            if source in ("microphone", "system"):
                unfinished.setdefault(recording_id, {})[source] = wav
        for recording_id, files in unfinished.items():
            recording = recordings_repo.get_recording(self._db, recording_id)
            if recording is None or (self.current and self.current.id == recording_id):
                continue
            try:
                metadata = recording["metadata"] | {"stopped_early": "Trivim closed before this recording was finished. The audio up to that point was recovered."}
                await self._save_audio(recording_id, files, metadata)
                logger.info("capture=%s recovered", recording_id)
            except Exception:
                logger.exception("capture=%s could not be recovered", recording_id)

    # Events, all on the event loop

    def _on_audio(self, source: Source, position_ms: int, pcm: bytes) -> None:
        if self.current and (transcriber := self.current.transcribers.get(source)):
            transcriber.push(position_ms, pcm)

    def _on_levels(self, levels: dict[str, float], elapsed_ms: int, microphone_problem: str | None) -> None:
        self._publish("audio.level", levels=levels, elapsed_ms=elapsed_ms, microphone_problem=microphone_problem)

    def _on_warning(self, code: str, message: str) -> None:
        if self.current:
            warnings = self.current.metadata.setdefault("warnings", [])
            if message not in warnings:
                warnings.append(message)
        self._publish("provider.warning", code=code, message=message)

    def _on_stopped_early(self, reason: str) -> None:
        if self.current:
            self._end(self.current, reason)

    def _on_text(self, source: Source, text: LiveText) -> None:
        capture = self.current
        if capture is None or capture.job_id is None:
            return
        details = {"source": source, "text": text.text, "start_ms": text.start_ms, "end_ms": text.end_ms}
        if not text.is_final:
            self._publish("transcript.partial", **details)
            return
        segment_id = speaker = None
        if text.text:
            # Two sources are two streams with separate numbering, so the label says which one it counts.
            label = f"{SOURCE_LABELS[source]}, speaker" if capture.mode == "combined" else "Speaker"
            segment_id, speaker = transcripts_repo.append_live_segment(
                self._db, capture.job_id, text.text, text.start_ms or 0, text.end_ms or 0, source, text.speaker, label)
        # Sent even when empty, because it clears the interim text.
        self._publish("transcript.segment_final", id=segment_id, speaker=speaker, **details)

    def _publish(self, kind: str, **details: Any) -> None:
        if self.current:
            self._publish_to(self.current, kind, **details)

    def _publish_to(self, capture: Capture, kind: str, **details: Any) -> None:
        capture.event_number += 1
        event = {"type": kind, "recording_id": capture.id, "event_id": capture.event_number, "timestamp": datetime.now(UTC).isoformat()} | details
        for listener in capture.listeners:
            # A stalled window misses level updates only; losing anything else would show the wrong text.
            if kind == "audio.level" and listener.qsize() > EVENT_BACKLOG // 2:
                continue
            listener.put_nowait(event)

    def listen(self, recording_id: str) -> tuple[Capture, asyncio.Queue[dict[str, Any]]]:
        """Start with everything said so far, so a reopened window catches up."""
        capture = self._active(recording_id)
        listener: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        transcript = transcripts_repo.latest(self._db, capture.id)
        listener.put_nowait({
            "type": "capture.started", "recording_id": capture.id, "event_id": capture.event_number, "timestamp": datetime.now(UTC).isoformat(),
            **self.describe(), "segments": transcript["segments"] if transcript else [],
        })
        capture.listeners.add(listener)
        return capture, listener


def encode_event(event: dict[str, Any]) -> str:
    return json.dumps(event, ensure_ascii=False)
