from __future__ import annotations

import errno
import json
import math
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


SUPPORTED_EXTENSIONS = {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".mp4", ".mov", ".webm"}
PROBE_TIMEOUT_SECONDS = 120
# Demuxers behind the supported extensions. Playlist formats are left out because
# a renamed playlist could make ffprobe open other files or network addresses.
ALLOWED_DEMUXERS = "mp3,wav,mov,flac,aac,ogg,matroska"
DEFAULT_MAX_MEDIA_BYTES = 2 * 1024 * 1024 * 1024


class MediaValidationError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class MediaInfo:
    duration_ms: int
    audio_codec: str
    channels: int | None
    sample_rate: int | None


def _max_media_bytes() -> int:
    configured = os.environ.get("TRIVIM_MAX_MEDIA_BYTES")
    if configured is None:
        return DEFAULT_MAX_MEDIA_BYTES
    try:
        value = int(configured)
    except ValueError:
        raise RuntimeError("TRIVIM_MAX_MEDIA_BYTES must be a positive integer.") from None
    if value <= 0:
        raise RuntimeError("TRIVIM_MAX_MEDIA_BYTES must be a positive integer.")
    return value


def _ffprobe_path() -> str | None:
    override = os.environ.get("TRIVIM_FFPROBE_PATH")
    if override:
        path = Path(override)
        return str(path) if path.is_file() else None
    sidecar_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    bundled = sidecar_dir / "ffprobe.exe"
    if bundled.is_file():
        return str(bundled)
    return shutil.which("ffprobe") or shutil.which("ffprobe.exe")


def ffmpeg_tool(name: str) -> str | None:
    """Find ffmpeg or ffprobe. Both ship in the same folder."""
    ffprobe = _ffprobe_path()
    if ffprobe is None:
        return None
    tool = Path(ffprobe).with_name(f"{name}{Path(ffprobe).suffix}")
    return str(tool) if tool.is_file() else None


def probe_media(source: Path) -> MediaInfo:
    """Validate the actual container and audio stream without shell interpolation."""
    if source.stat().st_size > _max_media_bytes():
        raise MediaValidationError("MEDIA_TOO_LARGE", "The selected file exceeds the configured import size limit.")
    executable = _ffprobe_path()
    if executable is None:
        raise MediaValidationError("FFPROBE_UNAVAILABLE", "Media validation is unavailable because FFmpeg tools are not installed with this build.")
    args = [
        executable,
        "-v", "error",
        "-protocol_whitelist", "file",
        "-format_whitelist", ALLOWED_DEMUXERS,
        "-show_entries", "format=duration:stream=codec_type,codec_name,channels,sample_rate",
        "-of", "json",
        str(source),
    ]
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise MediaValidationError("MEDIA_PROBE_TIMEOUT", "Media validation took too long. Choose a shorter or smaller file.") from None
    except OSError:
        raise MediaValidationError("MEDIA_PROBE_FAILED", "The selected file could not be inspected.") from None
    if result.returncode != 0:
        raise MediaValidationError("MEDIA_INVALID", "The file is corrupt or uses an unsupported media format.")
    try:
        details = json.loads(result.stdout)
        streams = details.get("streams", [])
        audio = next(stream for stream in streams if stream.get("codec_type") == "audio")
        duration = float(details.get("format", {}).get("duration", "nan"))
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("invalid duration")
        channels = int(audio["channels"]) if audio.get("channels") is not None else None
        sample_rate = int(audio["sample_rate"]) if audio.get("sample_rate") is not None else None
    except (ValueError, TypeError, KeyError, StopIteration, json.JSONDecodeError):
        raise MediaValidationError("MEDIA_INVALID", "The file does not contain a readable audio stream with a valid duration.") from None
    return MediaInfo(
        duration_ms=round(duration * 1000),
        audio_codec=str(audio.get("codec_name") or "unknown"),
        channels=channels,
        sample_rate=sample_rate,
    )


def copy_to_library(source: Path, media_dir: Path, recording_id: str) -> Path:
    """Copy a source to a generated, contained path and publish it atomically."""
    media_dir.mkdir(parents=True, exist_ok=True)
    destination = media_dir / f"{recording_id}{source.suffix.lower()}"
    partial = destination.with_suffix(destination.suffix + ".partial")
    try:
        shutil.copyfile(source, partial)
        shutil.copystat(source, partial)
        partial.replace(destination)
    except OSError as error:
        partial.unlink(missing_ok=True)
        # 112 is ERROR_DISK_FULL, which Windows does not always map to ENOSPC.
        if error.errno == errno.ENOSPC or getattr(error, "winerror", None) == 112:
            raise MediaValidationError("DISK_FULL", f"There is not enough free space in {media_dir}. Free some space and try again.") from None
        raise MediaValidationError("MEDIA_COPY_FAILED", "The media file could not be copied into the local library.") from None
    return destination


def remove_partial_copies(media_dir: Path) -> None:
    """Clear copies that a crash or power loss interrupted before they were published."""
    for partial in media_dir.glob("*.partial"):
        try:
            partial.unlink()
        except OSError:
            continue


def remove_from_library(path: Path, media_dir: Path) -> None:
    """Delete a managed media file, refusing anything outside the library folder."""
    if not path.resolve().is_relative_to(media_dir.resolve()):
        raise MediaValidationError("MEDIA_OUTSIDE_LIBRARY", "This recording's file is outside the Trivim library, so it was not deleted.")
    try:
        path.unlink(missing_ok=True)
    except OSError:
        raise MediaValidationError("MEDIA_IN_USE", "The media file is in use by another program. Close it and try again.") from None


def ffprobe_version() -> str | None:
    executable = _ffprobe_path()
    if executable is None:
        return None
    try:
        result = subprocess.run(
            [executable, "-version"], capture_output=True, text=True, timeout=10, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.stdout.split()[2]
    except (OSError, subprocess.SubprocessError, IndexError):
        return None
