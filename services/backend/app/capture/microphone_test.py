"""Listens to a microphone for a moment so the user can see that it works. Nothing is stored or sent."""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

from app.capture.audio import SoundCheck, stored_channels, to_mono, to_stored
from app.capture.devices import AudioDevice, AudioSystem, CaptureError, InputStream, choose, silence_advice

logger = logging.getLogger("trivim.capture")

MAX_SECONDS = 30  # A test that is left alone must not keep the microphone open.
LOST_SECONDS = 5


class MicrophoneTest(threading.Thread):
    def __init__(self, wanted: str | None, audio_system: Callable[[], AudioSystem]):
        super().__init__(name="trivim-microphone-test", daemon=True)
        self._wanted, self._audio_system = wanted, audio_system
        self._queue: queue.Queue[bytes] = queue.Queue()
        self._ready, self._stop_requested = threading.Event(), threading.Event()
        self._failure: CaptureError | None = None
        self._device: AudioDevice | None = None
        self._frames = 0
        self._peak = 0.0
        self._sound = SoundCheck()
        self._problem: str | None = None

    def open(self) -> None:
        """Start, and return once the microphone is open."""
        self.start()
        self._ready.wait()
        if self._failure:
            self.join()
            raise self._failure

    def finish(self) -> dict[str, Any]:
        self._stop_requested.set()
        self.join()
        return self.report()

    def report(self) -> dict[str, Any]:
        """`level` is the loudest moment since the last report."""
        assert self._device
        peak, self._peak = self._peak, 0.0
        return {
            "device": self._device.id, "running": self.is_alive(), "level": round(peak / 32768, 3), "heard": self._sound.heard,
            "captured_ms": self._frames * 1000 // self._device.sample_rate, "problem": self._problem,
        }

    def run(self) -> None:
        system: AudioSystem | None = None
        stream: InputStream | None = None
        try:
            system = self._audio_system()
            self._device = choose(system.devices(), "microphone", self._wanted)
            stream = system.open(self._device, self._queue.put)
            stream.start()
            self._ready.set()
            self._listen(stream, self._device)
        except CaptureError as error:
            self._failure = error
        except Exception:
            logger.exception("the microphone test failed")
            self._problem = "The microphone could not be tested. Details are in the log."
            self._failure = CaptureError("CAPTURE_START_FAILED", self._problem)
        finally:
            if stream:
                stream.close()
            if system:
                system.close()
            self._ready.set()

    def _listen(self, stream: InputStream, device: AudioDevice) -> None:
        started = last_audio = time.monotonic()
        while not self._stop_requested.is_set() and time.monotonic() - started < MAX_SECONDS:
            try:
                data = self._queue.get(timeout=0.05)
            except queue.Empty:
                if not stream.is_active() or time.monotonic() - last_audio > LOST_SECONDS:
                    self._problem = f"{device.id} stopped sending audio. Check that it is still connected, then test again."
                    return
                continue
            last_audio = time.monotonic()
            samples = to_mono(to_stored(data, device.channels), stored_channels(device.channels))
            self._frames += len(samples)
            self._peak = max(self._peak, float(abs(samples).max(initial=0)))
            self._sound.add(samples)
        if not self._sound.heard:
            self._problem = silence_advice(device)
