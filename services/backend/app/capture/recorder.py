"""Records one or two sources to disk on a thread of its own.

All sources share one monotonic clock. Each file starts when the recording starts and
missing audio is written as silence, so the files stay in step with each other.
"""
from __future__ import annotations

import logging
import queue
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.capture.audio import Resampler, SoundCheck, WavWriter, stored_channels, to_mono, to_pcm, to_stored
from app.capture.devices import AudioDevice, AudioSystem, CaptureError, InputStream, Source, choose, open_error, silence_advice

logger = logging.getLogger("trivim.capture")

QUEUE_CHUNKS = 400  # About ten seconds from two sources.
LIVE_BLOCK_MS = 100
FILL_AFTER_SECONDS = 0.5
MICROPHONE_LOST_SECONDS = 5
ASLEEP_AFTER_SECONDS = 10
MICROPHONE_SILENT_SECONDS = 8
CHECKPOINT_SECONDS = 5
MAX_SECONDS = 4 * 60 * 60
MAX_FILE_BYTES = 3_900_000_000  # A WAV file cannot describe more than 4 GB.
MIN_FREE_BYTES = 200_000_000


class RecorderEvents(Protocol):
    """Called on the recorder's thread."""

    def live_audio(self, source: Source, position_ms: int, pcm: bytes) -> None: ...

    def levels(self, levels: dict[str, float], elapsed_ms: int, microphone_problem: str | None) -> None:
        """`microphone_problem` is advice, for as long as the microphone has been silent from the start."""

    def warning(self, code: str, message: str) -> None: ...

    def ended(self, reason: str | None) -> None:
        """The recording is over. `reason` is a message when it was not the user's choice."""


@dataclass(slots=True)
class Track:
    stream: InputStream
    writer: WavWriter
    resampler: Resampler
    live_rate: int
    last_audio: float = 0
    heard_any: bool = False
    peak: float = 0
    sound: SoundCheck = field(default_factory=SoundCheck)
    dropped: bool = False
    live_sent: int = 0
    pending: bytearray = field(default_factory=bytearray)

    @property
    def device(self) -> AudioDevice:
        return self.stream.device


class Recorder(threading.Thread):
    def __init__(
        self, sources: dict[Source, str | None], folder: Path, file_prefix: str, live_rate: int | None, events: RecorderEvents,
        audio_system: Callable[[], AudioSystem], clock: Callable[[], float] = time.monotonic,
    ):
        super().__init__(name="trivim-recorder", daemon=True)
        self._sources, self._folder, self._prefix, self._live_rate = sources, folder, file_prefix, live_rate
        self._events, self._audio_system, self._clock = events, audio_system, clock
        self._queue: queue.Queue[tuple[int, bytes]] = queue.Queue(QUEUE_CHUNKS)
        self._ready = threading.Event()
        self._stop_requested = threading.Event()
        self._want_paused = False
        self._paused = False
        self._failure: CaptureError | None = None
        self._active_seconds = 0.0  # Before the current unpaused stretch.
        self._running_since = 0.0
        self.tracks: list[Track] = []
        self.gaps: list[dict[str, Any]] = []
        self._microphone_problem: str | None = None

    # Called from other threads.

    def open(self) -> None:
        """Start, and return once audio is being recorded."""
        self.start()
        self._ready.wait()
        if self._failure:
            self.join()
            raise self._failure

    def set_paused(self, paused: bool) -> None:
        self._want_paused = paused

    def finish(self) -> None:
        self._stop_requested.set()
        self.join()

    @property
    def elapsed_ms(self) -> int:
        since = 0.0 if self._paused or not self._running_since else self._clock() - self._running_since
        return round((self._active_seconds + since) * 1000)

    @property
    def silent_devices(self) -> list[AudioDevice]:
        """Devices that delivered nothing but silence."""
        return [track.device for track in self.tracks if not track.sound.heard]

    # The recorder's own thread.

    def run(self) -> None:
        reason: str | None = None
        system: AudioSystem | None = None
        try:
            system = self._audio_system()
            self._open_tracks(system)
        except CaptureError as error:
            self._failure = error
        except OSError:
            logger.exception("capture could not start")
            self._failure = CaptureError("CAPTURE_START_FAILED", "Recording could not start. Check that the disk has free space, then try again.")
        except Exception:
            logger.exception("capture could not start")
            self._failure = CaptureError("CAPTURE_START_FAILED", "Windows audio could not be started. Details are in the log.")
        if self._failure:
            self._close(system)
            for track in self.tracks:
                track.writer.path.unlink(missing_ok=True)
            self._ready.set()
            return
        self._ready.set()
        try:
            reason = self._record()
        except OSError:
            logger.exception("capture stopped by a disk error")
            reason = "Trivim could not write to the disk, which may be full. The audio recorded up to that point was kept."
        except Exception:
            logger.exception("capture stopped unexpectedly")
            reason = "Recording stopped because of an internal error. The audio recorded up to that point was kept."
        self._close(system)
        self._events.ended(reason)

    def _open_tracks(self, system: AudioSystem) -> None:
        devices = system.devices()
        for index, (source, wanted) in enumerate(self._sources.items()):
            device = choose(devices, source, wanted)
            stream = system.open(device, lambda data, i=index: self._receive(i, data))
            try:
                writer = WavWriter(self._folder / f"{self._prefix}-{source}.capture.wav", device.sample_rate, stored_channels(device.channels))
            except OSError:
                stream.close()
                raise
            rate = self._live_rate or device.sample_rate
            self.tracks.append(Track(stream, writer, Resampler(device.sample_rate, rate), rate))
        now = self._clock()
        self._running_since = now
        for track in self.tracks:
            track.last_audio = now
            try:
                track.stream.start()
            except OSError:
                raise open_error(track.device) from None

    def _receive(self, index: int, data: bytes) -> None:
        """On the audio system's thread, which must never wait."""
        try:
            self._queue.put_nowait((index, data))
        except queue.Full:
            if index < len(self.tracks):
                self.tracks[index].dropped = True

    def _record(self) -> str | None:
        last_pass = last_checkpoint = last_levels = self._clock()
        while not self._stop_requested.is_set():
            self._take(timeout=0.05)
            now = self._clock()
            if now - last_pass > ASLEEP_AFTER_SECONDS and not self._paused:
                # The computer slept. That time is left out instead of being recorded as silence.
                self._running_since += now - last_pass
                for track in self.tracks:
                    track.last_audio = now
                self._gap("computer_asleep", now - last_pass)
                self._events.warning("CAPTURE_SLEPT", "The computer was asleep for part of this recording. That time is not in the audio.")
            last_pass = now
            if self._want_paused != self._paused:
                self._switch_pause(now)
            if self._paused:
                last_checkpoint = now
                continue
            for track in self.tracks:
                if reason := self._keep_in_step(track, now):
                    return reason
            if now - last_levels >= LIVE_BLOCK_MS / 1000:
                last_levels = now
                self._events.levels({t.device.source: round(t.peak / 32768, 3) for t in self.tracks}, self.elapsed_ms, self._check_microphone())
                for track in self.tracks:
                    track.peak = 0
            if now - last_checkpoint >= CHECKPOINT_SECONDS:
                last_checkpoint = now
                for track in self.tracks:
                    track.writer.checkpoint()
                if reason := self._limit_reached():
                    return reason
        if not self._paused:
            self._settle()
        return None

    def _check_microphone(self) -> str | None:
        silent = next((device for device in self.silent_devices if device.source == "microphone"), None)
        if silent is None or self.elapsed_ms < MICROPHONE_SILENT_SECONDS * 1000:
            self._microphone_problem = None
        elif self._microphone_problem is None:
            self._microphone_problem = silence_advice(silent)
        return self._microphone_problem

    def _limit_reached(self) -> str | None:
        if self.elapsed_ms >= MAX_SECONDS * 1000 or any(t.writer.data_bytes >= MAX_FILE_BYTES for t in self.tracks):
            return "The recording reached the longest length Trivim supports, so it was stopped and saved. Start another to continue."
        if shutil.disk_usage(self._folder).free < MIN_FREE_BYTES:
            return "The disk is almost full, so the recording was stopped and saved."
        return None

    def _take(self, timeout: float) -> None:
        """Write everything that is waiting."""
        try:
            item = self._queue.get(timeout=timeout)
            while True:
                index, data = item
                if not self._paused:
                    self._write(self.tracks[index], data)
                item = self._queue.get_nowait()
        except queue.Empty:
            return

    def _write(self, track: Track, data: bytes) -> None:
        track.last_audio = self._clock()
        track.heard_any = True
        self._store(track, to_stored(data, track.device.channels))

    def _store(self, track: Track, pcm: bytes) -> None:
        track.writer.write(pcm)
        mono = to_mono(pcm, track.writer.channels)
        if len(mono):
            track.peak = max(track.peak, float(abs(mono).max()))
            track.sound.add(mono)
        if self._live_rate is None:
            return
        track.pending += to_pcm(track.resampler.process(mono))
        block = track.live_rate * LIVE_BLOCK_MS // 1000 * 2
        while len(track.pending) >= block:
            self._events.live_audio(track.device.source, track.live_sent * LIVE_BLOCK_MS, bytes(track.pending[:block]))
            track.live_sent += 1
            del track.pending[:block]

    def _keep_in_step(self, track: Track, now: float) -> str | None:
        """Fill time that brought no audio, and notice a device that has gone."""
        silent_for = now - track.last_audio
        is_microphone = track.device.source == "microphone"
        if not track.stream.is_active() or (is_microphone and silent_for > MICROPHONE_LOST_SECONDS):
            return f"{track.device.id} was disconnected or stopped, so the recording was stopped. The audio recorded up to that point was kept."
        behind = self.elapsed_ms / 1000 - track.writer.frames / track.writer.sample_rate
        if behind > FILL_AFTER_SECONDS and silent_for > FILL_AFTER_SECONDS:
            # Windows sends nothing for an output that is playing nothing, so for system audio this is ordinary silence.
            if is_microphone and track.heard_any:
                self._gap("microphone_silent", behind)
            self._fill(track, behind)
        elif track.dropped:
            track.dropped = False
            self._gap("audio_dropped", max(behind, 0), track.device.source)
            self._events.warning("CAPTURE_OVERFLOW", "This computer was too busy to keep up, so a moment of audio is missing.")
            if behind > 0:
                self._fill(track, behind)
        return None

    def _fill(self, track: Track, seconds: float) -> None:
        frames = int(seconds * track.writer.sample_rate)
        step = track.writer.sample_rate  # A second at a time, to keep memory small.
        for start in range(0, frames, step):
            self._store(track, bytes(min(step, frames - start) * track.writer.channels * 2))

    def _settle(self) -> None:
        """Write what has arrived, then bring the clock and every file to the same point."""
        active = self.elapsed_ms / 1000
        for track in self.tracks:
            track.stream.stop()
        self._take(timeout=0.01)
        # A device can hand over its last block slightly early. Moving the clock up to the
        # longest file keeps repeated pauses from pushing the tracks apart.
        lengths = [track.writer.frames / track.writer.sample_rate for track in self.tracks]
        self._active_seconds = max(active, *lengths)
        self._running_since = 0.0
        for track, length in zip(self.tracks, lengths, strict=True):
            self._fill(track, self._active_seconds - length)

    def _switch_pause(self, now: float) -> None:
        if self._want_paused:
            self._settle()
            self._paused = True
            self._gap("paused", 0)
            self._paused_at = now
            for track in self.tracks:
                track.writer.checkpoint()
        else:
            self.gaps[-1]["length_ms"] = round((now - self._paused_at) * 1000)
            for track in self.tracks:
                track.stream.start()
                track.last_audio = now
            self._running_since = now
            self._paused = False

    def _gap(self, kind: str, seconds: float, source: str | None = None) -> None:
        gap = {"kind": kind, "at_ms": self.elapsed_ms, "length_ms": round(seconds * 1000)}
        self.gaps.append(gap | ({"source": source} if source else {}))

    def _close(self, system: AudioSystem | None) -> None:
        for track in self.tracks:
            track.stream.close()
            try:
                track.writer.close()
            except OSError:
                logger.exception("a capture file could not be closed cleanly")  # Start-up repairs its header.
        if system:
            system.close()
