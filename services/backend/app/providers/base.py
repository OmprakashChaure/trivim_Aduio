"""Provider-independent types shared by every speech-to-text adapter."""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class ProviderError(Exception):
    """A failure that is safe to show. Never built from raw provider text."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    """Describes what works in Trivim, which can be less than the service offers."""

    file_transcription: bool
    streaming_transcription: bool
    diarization: bool
    word_timestamps: bool
    segment_timestamps: bool
    automatic_language_detection: bool
    supported_languages: list[str] | str
    supported_file_types: list[str]
    max_file_bytes: int | None
    max_duration_seconds: int | None
    supports_separate_channels: bool
    live_languages: list[str] | str = field(default_factory=list)
    live_diarization: bool = False  # `diarization` is about files.


@dataclass(frozen=True, slots=True)
class UploadLimits:
    """What one request may carry. Longer audio is split; small plain audio is sent untouched."""

    max_bytes: int
    max_part_ms: int
    split_window_ms: int
    direct_suffixes: frozenset[str] = frozenset({".flac", ".mp3", ".m4a", ".ogg", ".wav"})


@dataclass(frozen=True, slots=True)
class FileTranscriptionRequest:
    audio_path: Path
    language: str | None = None
    previous_text: str = ""
    diarize: bool = False


@dataclass(frozen=True, slots=True)
class Segment:
    text: str
    start_ms: int | None = None
    end_ms: int | None = None
    speaker: str | None = None


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    text: str
    languages: list[str] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class LiveText:
    """Text from a stream. Each interim text replaces the one before it; final text is permanent."""

    text: str
    is_final: bool
    start_ms: int | None = None
    end_ms: int | None = None
    speaker: str | None = None  # Only means something within one connection.


class StreamingSession(Protocol):
    async def send_audio(self, pcm: bytes) -> None:
        """Send 16-bit mono PCM at the provider's `live_sample_rate`."""

    async def keep_alive(self) -> None: ...

    async def finish(self) -> None:
        """Ask for the last results. `events` ends once they have arrived."""

    def events(self) -> AsyncIterator[LiveText]: ...

    async def close(self) -> None: ...


class ASRProvider(Protocol):
    key: str
    name: str
    model: str
    live_model: str | None
    live_sample_rate: int
    credential_label: str
    credential_testable: bool
    capabilities: ProviderCapabilities
    limits: UploadLimits

    def check_credential(self, secret: str) -> str:
        """Return the form to store, or raise ProviderError when it cannot be a credential."""

    async def validate_credentials(self, secret: str) -> None: ...

    async def transcribe_file(self, secret: str, request: FileTranscriptionRequest) -> TranscriptionResult: ...

    async def open_stream(self, secret: str, language: str | None, diarize: bool = False) -> StreamingSession:
        """`diarize` is only asked of providers that declare `live_diarization`."""


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    start_ms: int
    end_ms: int
    speaker: str | None = None


def group_words(words: list[Word]) -> list[Segment]:
    """Form readable, subtitle-sized segments at speaker changes, pauses and sentence ends."""
    segments: list[Segment] = []
    current: list[Word] = []

    def flush() -> None:
        if current:
            segments.append(Segment(" ".join(w.text for w in current), current[0].start_ms, current[-1].end_ms, current[0].speaker))
            current.clear()

    for word in words:
        if current:
            last = current[-1]
            length = sum(len(w.text) + 1 for w in current)
            if (
                word.speaker != last.speaker
                or word.start_ms - last.end_ms > 1000
                or last.text.endswith((".", "?", "!", "।"))
                or length + len(word.text) > 160
                or word.end_ms - current[0].start_ms > 12_000
            ):
                flush()
        current.append(word)
    flush()
    return segments


def seconds_to_ms(value: float | str) -> int:
    """Accept 1.5 and Google's "1.500s"."""
    return round(float(value.removesuffix("s") if isinstance(value, str) else value) * 1000)
