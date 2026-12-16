"""Turns a library file into audio a provider accepts, without touching the original."""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.media import ALLOWED_DEMUXERS, MediaValidationError, ffmpeg_tool
from app.providers.base import UploadLimits

SHORTEST_PART_MS = 10_000
DIRECT_FORMATS = {".flac": "flac", ".mp3": "mp3", ".m4a": "m4a", ".ogg": "ogg", ".wav": "wav"}
INPUT_GUARDS = ["-protocol_whitelist", "file", "-format_whitelist", ALLOWED_DEMUXERS]
SPEECH_MP3 = ["-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "64k"]


@dataclass(frozen=True, slots=True)
class AudioPart:
    path: Path
    start_ms: int


async def run_tool(tool: str, *args: str, timeout: float) -> tuple[bytes, bytes]:
    executable = ffmpeg_tool(tool)
    if executable is None:
        raise MediaValidationError("FFMPEG_UNAVAILABLE", "Audio cannot be prepared because FFmpeg is not installed with this build.")
    process = await asyncio.create_subprocess_exec(
        executable, *args,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        raise MediaValidationError("AUDIO_PREPARATION_TIMEOUT", "Preparing the audio took too long.") from None
    finally:
        # Also reached on cancellation; the file must be released before cleanup.
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode != 0:
        raise MediaValidationError("AUDIO_PREPARATION_FAILED", "The audio could not be prepared. The file may be damaged, or the disk may be full.")
    return stdout, stderr


async def _can_upload_directly(source: Path, duration_ms: int, limits: UploadLimits) -> bool:
    suffix = source.suffix.lower()
    if suffix not in limits.direct_suffixes or duration_ms > limits.max_part_ms or source.stat().st_size > limits.max_bytes:
        return False
    stdout, _ = await run_tool("ffprobe", "-v", "error", *INPUT_GUARDS, "-show_entries", "format=format_name:stream=codec_type", "-of", "json", str(source), timeout=120)
    details = json.loads(stdout)
    only_audio = all(stream.get("codec_type") == "audio" for stream in details["streams"])
    return only_audio and DIRECT_FORMATS[suffix] in details["format"]["format_name"].split(",")


def choose_splits(duration_ms: int, silences: list[tuple[int, int]], limits: UploadLimits) -> list[int]:
    """Cut at the middle of the longest pause near the end of each part, or at the limit if there is none."""
    splits: list[int] = []
    start = 0
    while duration_ms - start > limits.max_part_ms:
        limit = min(start + limits.max_part_ms, duration_ms - SHORTEST_PART_MS)
        pauses = [(end - begin, (begin + end) // 2) for begin, end in silences if limit - limits.split_window_ms <= (begin + end) // 2 <= limit]
        start = max(pauses)[1] if pauses else limit
        splits.append(start)
    return splits


def parse_silences(log: str) -> list[tuple[int, int]]:
    return [
        (round(float(start) * 1000), round(float(end) * 1000))
        for start, end in re.findall(r"silence_start: (-?[\d.]+).*?silence_end: ([\d.]+)", log, re.DOTALL)
    ]


async def prepare_audio(source: Path, duration_ms: int, work_dir: Path, limits: UploadLimits) -> list[AudioPart]:
    if await _can_upload_directly(source, duration_ms, limits):
        return [AudioPart(source, 0)]
    timeout = max(300, duration_ms / 1000)
    read_source = [*INPUT_GUARDS, "-i", str(source), "-map", "0:a:0", "-map_metadata", "-1"]
    if duration_ms <= limits.max_part_ms:
        output = work_dir / "part-0.mp3"
        await run_tool("ffmpeg", "-v", "error", *read_source, *SPEECH_MP3, str(output), timeout=timeout)
        parts = [AudioPart(output, 0)]
    else:
        # A lossless intermediate gives exact cut points, which compressed files do not.
        whole = work_dir / "whole.flac"
        _, log = await run_tool(
            "ffmpeg", "-hide_banner", "-nostats", "-v", "info", *read_source, "-ac", "1", "-ar", "16000",
            "-af", "silencedetect=noise=-35dB:d=0.4", str(whole), timeout=timeout,
        )
        edges = [0, *choose_splits(duration_ms, parse_silences(log.decode("utf-8", "replace")), limits), None]
        parts = []
        for index, (start, end) in enumerate(zip(edges, edges[1:])):
            output = work_dir / f"part-{index}.mp3"
            length = ["-t", f"{(end - start) / 1000}"] if end is not None else []
            await run_tool("ffmpeg", "-v", "error", "-ss", f"{start / 1000}", *length, "-i", str(whole), *SPEECH_MP3, str(output), timeout=timeout)
            parts.append(AudioPart(output, start))
        whole.unlink()
    if any(part.path.stat().st_size > limits.max_bytes for part in parts):
        raise MediaValidationError("AUDIO_TOO_LARGE", "The audio is still too large for the provider after compression.")
    return parts
