"""Sample handling: crash-safe WAV files and conversion for live transcription.

Everything here is signed 16-bit little-endian PCM.
"""
from __future__ import annotations

import os
import struct
from math import gcd
from pathlib import Path

import numpy as np
import numpy.typing as npt

Samples = npt.NDArray[np.float32]
HEADER_BYTES = 44
# About -65 dB. A microphone socket without a signal measured -89 dB, with a click up to -70. Speech is far above this.
SOUND_LEVEL = 18.0
SOUND_BLOCKS = 3  # One click is not a sound.


def wav_header(data_bytes: int, sample_rate: int, channels: int) -> bytes:
    frame = channels * 2
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + data_bytes, b"WAVE", b"fmt ", 16, 1, channels, sample_rate, sample_rate * frame, frame, 16, b"data", data_bytes
    )


class WavWriter:
    """A WAV file whose header is refreshed as it grows, so a crash loses seconds and not the file."""

    def __init__(self, path: Path, sample_rate: int, channels: int):
        self.path, self.sample_rate, self.channels = path, sample_rate, channels
        self.frames = 0
        self._file = path.open("xb")
        self._file.write(wav_header(0, sample_rate, channels))

    @property
    def duration_ms(self) -> int:
        return self.frames * 1000 // self.sample_rate

    @property
    def data_bytes(self) -> int:
        return self.frames * self.channels * 2

    def write(self, pcm: bytes) -> None:
        self._file.write(pcm)
        self.frames += len(pcm) // (self.channels * 2)

    def checkpoint(self) -> None:
        end = self._file.tell()
        self._file.seek(0)
        self._file.write(wav_header(self.data_bytes, self.sample_rate, self.channels))
        self._file.seek(end)
        self._file.flush()
        os.fsync(self._file.fileno())

    def close(self) -> None:
        try:
            self.checkpoint()
        finally:
            self._file.close()


def repair_wav(path: Path) -> tuple[int, int, int] | None:
    """Make the header match what reached the disk. Returns duration in ms, sample rate and channels."""
    with path.open("r+b") as file:
        header = file.read(HEADER_BYTES)
        if len(header) < HEADER_BYTES or header[:4] != b"RIFF" or header[36:40] != b"data":
            return None
        channels, sample_rate = struct.unpack_from("<HI", header, 22)
        if not channels or not sample_rate:
            return None
        frames = (path.stat().st_size - HEADER_BYTES) // (channels * 2)
        if not frames:
            return None
        file.truncate(HEADER_BYTES + frames * channels * 2)
        file.seek(0)
        file.write(wav_header(frames * channels * 2, sample_rate, channels))
    return frames * 1000 // sample_rate, sample_rate, channels


def stored_channels(channels: int) -> int:
    """Stereo is kept as it is; surround output is reduced to one channel."""
    return channels if channels <= 2 else 1


def to_stored(pcm: bytes, channels: int) -> bytes:
    if channels <= 2:
        return pcm
    return np.frombuffer(pcm, "<i2").reshape(-1, channels).mean(axis=1).astype("<i2").tobytes()


def to_mono(pcm: bytes, channels: int) -> Samples:
    samples = np.frombuffer(pcm, "<i2").astype(np.float32)
    return samples if channels == 1 else samples.reshape(-1, channels).mean(axis=1, dtype=np.float32)


def to_pcm(samples: Samples) -> bytes:
    return np.clip(np.rint(samples), -32768, 32767).astype("<i2").tobytes()


class SoundCheck:
    """Tells a working input from one that only delivers silence or faint electrical noise."""

    def __init__(self) -> None:
        self._loud_blocks = 0

    def add(self, mono: Samples) -> None:
        # The spread around the average, because some sound cards add a constant offset.
        if not self.heard and len(mono) and float(mono.std()) > SOUND_LEVEL:
            self._loud_blocks += 1

    @property
    def heard(self) -> bool:
        return self._loud_blocks >= SOUND_BLOCKS


class Resampler:
    """Changes the sample rate of a continuous mono stream, block by block, without clicks between blocks."""

    TAPS = 63

    def __init__(self, source_rate: int, target_rate: int):
        divisor = gcd(source_rate, target_rate)
        # Output sample n sits at input position n * step / scale, kept as whole numbers so it never drifts.
        self._step, self._scale = source_rate // divisor, target_rate // divisor
        self._next = 0
        cutoff = 0.45 * min(1.0, target_rate / source_rate)
        n = np.arange(self.TAPS) - (self.TAPS - 1) / 2
        kernel = np.sinc(2 * cutoff * n) * np.hamming(self.TAPS)
        self._kernel = (kernel / kernel.sum()).astype(np.float32)
        self._history = np.zeros(self.TAPS - 1, np.float32)
        self._last = np.zeros(1, np.float32)
        self._same = source_rate == target_rate

    def process(self, samples: Samples) -> Samples:
        if self._same or not len(samples):
            return samples
        joined = np.concatenate((self._history, samples))
        self._history = joined[-(self.TAPS - 1):]
        # The previous block's final sample sits at index 0 so that positions between blocks can be reached.
        filtered = np.concatenate((self._last, np.convolve(joined, self._kernel, "valid")))
        self._last = filtered[-1:]
        available = len(samples) * self._scale
        positions = np.arange(self._next, available, self._step)
        self._next = (int(positions[-1]) + self._step if len(positions) else self._next) - available
        return np.interp(positions / self._scale, np.arange(len(filtered)), filtered).astype(np.float32)
