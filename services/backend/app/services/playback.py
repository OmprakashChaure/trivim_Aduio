"""Short-lived addresses the audio player can use, since it cannot send the session header."""
from __future__ import annotations

import asyncio
import secrets
import time
from pathlib import Path

from app.services.audio import INPUT_GUARDS, run_tool

TICKET_SECONDS = 12 * 60 * 60
PREFIX = "playback-"


class PlaybackService:
    def __init__(self, cache_dir: Path):
        self._cache_dir = cache_dir
        self._tickets: dict[str, tuple[str, Path, float]] = {}
        self._converting = asyncio.Lock()
        for leftover in cache_dir.glob(f"{PREFIX}*"):
            leftover.unlink(missing_ok=True)

    def ticket(self, recording_id: str, path: Path) -> str:
        now = time.monotonic()
        self._tickets = {key: value for key, value in self._tickets.items() if value[2] > now}
        key = secrets.token_urlsafe(32)
        self._tickets[key] = (recording_id, path, now + TICKET_SECONDS)
        return key

    def path_for(self, key: str) -> Path | None:
        ticket = self._tickets.get(key)
        return ticket[1] if ticket and ticket[2] > time.monotonic() else None

    async def converted(self, recording_id: str, source: Path) -> Path:
        """A copy for files the built-in player cannot decode."""
        target = self._cache_dir / f"{PREFIX}{recording_id}.mp3"
        async with self._converting:
            if not target.is_file():
                partial = target.with_suffix(".partial.mp3")
                await run_tool("ffmpeg", "-v", "error", "-y", *INPUT_GUARDS, "-i", str(source), "-map", "0:a:0", "-c:a", "libmp3lame", "-b:a", "128k", str(partial), timeout=1800)
                partial.replace(target)
        return target

    def forget(self, recording_id: str) -> None:
        self._tickets = {key: value for key, value in self._tickets.items() if value[0] != recording_id}
        try:
            (self._cache_dir / f"{PREFIX}{recording_id}.mp3").unlink(missing_ok=True)
        except OSError:
            pass  # Still being read; the next start clears it.
