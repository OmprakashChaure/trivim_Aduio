"""Streams one source to a provider, reconnecting when the network drops. The recording never depends on it."""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable
from contextlib import suppress

from app.providers.base import ASRProvider, LiveText, ProviderError, StreamingSession

logger = logging.getLogger("trivim.live")

BLOCK_SECONDS = 0.1
MAX_WAITING_BLOCKS = 300  # Thirty seconds of audio.
# Catching up after a reconnect stays under AssemblyAI's limit of 1.25 times real time.
SHORTEST_BLOCK_INTERVAL = BLOCK_SECONDS / 1.2
KEEP_ALIVE_SECONDS = 4
FINISH_SECONDS = 15
RETRY_WAITS = (1, 2, 4, 8, 15, 30, 30, 30)


class LiveTranscriber:
    def __init__(
        self, provider: ASRProvider, secret: str, language: str | None,
        on_text: Callable[[LiveText], None], on_warning: Callable[[str, str], None], diarize: bool = False,
    ):
        self._provider, self._secret, self._language = provider, secret, language
        self._on_text, self._on_warning, self._diarize = on_text, on_warning, diarize
        self._connection = 0
        self._waiting: deque[tuple[int, bytes]] = deque()
        self._arrived = asyncio.Event()
        self._finishing = False
        self._stale = False  # Audio was discarded, so times on the open connection would be wrong.
        self._base_ms = 0  # Where in the recording the open connection began.
        self._position_ms = 0  # End of the last audio sent.
        self._last_final_ms = 0
        self._failures = 0
        self.error: ProviderError | None = None
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    def push(self, position_ms: int, pcm: bytes) -> None:
        if self.error or self._finishing:
            return
        if len(self._waiting) >= MAX_WAITING_BLOCKS:
            self._waiting.clear()
            self._stale = True
            self._on_warning("LIVE_TEXT_GAP", f"The connection to {self._provider.name} is too slow or down, so some live text is missing. The recording is complete, so you can transcribe it afterwards.")
        self._waiting.append((position_ms, pcm))
        self._arrived.set()

    async def finish(self) -> None:
        """Send what is left and wait for the last words."""
        self._finishing = True
        self._arrived.set()
        if self._task:
            done, _ = await asyncio.wait([self._task], timeout=FINISH_SECONDS + len(self._waiting) * SHORTEST_BLOCK_INTERVAL)
            if not done:
                await self.cancel()
                self._give_up(ProviderError("LIVE_TEXT_UNFINISHED", f"{self._provider.name} did not send its last words in time. The recording is complete, so you can transcribe it again."))

    async def cancel(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            await asyncio.wait([self._task])

    async def _run(self) -> None:
        while not (self._finishing and not self._waiting):
            if not self._waiting:
                self._arrived.clear()
                await self._arrived.wait()
                continue
            try:
                await self._one_connection()
                if self._finishing and not self._waiting:
                    return
            except ProviderError as error:
                logger.warning("provider=%s live connection ended code=%s", self._provider.key, error.code)
                if not error.retryable or self._finishing or self._failures >= len(RETRY_WAITS):
                    self._give_up(error)
                    return
                wait = RETRY_WAITS[self._failures]
                self._failures += 1
                self._on_warning("LIVE_RECONNECTING", f"The connection to {self._provider.name} dropped. Reconnecting. Recording continues."
                                 + (" Speakers are numbered afresh from here, so one person can get a second label." if self._diarize else ""))
                await asyncio.sleep(wait)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("live transcription failed unexpectedly")
                self._give_up(ProviderError("INTERNAL_ERROR", "Live text stopped because of an internal error. Recording continues."))
                return

    def _give_up(self, error: ProviderError) -> None:
        self.error = error
        self._waiting.clear()
        self._on_warning(error.code, f"Live text stopped. {error.message}" if not self._finishing else error.message)

    async def _one_connection(self) -> None:
        self._stale = False
        session = await self._provider.open_stream(self._secret, self._language, self._diarize)
        self._connection += 1
        try:
            if self._waiting:
                self._base_ms = self._waiting[0][0]
            sending = asyncio.create_task(self._send(session))
            receiving = asyncio.create_task(self._receive(session))
            try:
                await asyncio.wait([sending, receiving], return_when=asyncio.FIRST_COMPLETED)
                if sending.done() and not sending.exception():
                    await asyncio.wait([receiving], timeout=FINISH_SECONDS)
                # A refused connection fails both; the receiving side knows the better reason.
                for task in (receiving, sending):
                    if task.done() and (error := task.exception()):
                        raise error
            finally:
                for task in (sending, receiving):
                    task.cancel()
                    with suppress(asyncio.CancelledError, Exception):
                        await task
        finally:
            with suppress(Exception):
                await session.close()

    async def _send(self, session: StreamingSession) -> None:
        loop = asyncio.get_running_loop()
        while not self._stale:
            if self._waiting:
                position, pcm = self._waiting.popleft()
                sent_at = loop.time()
                await session.send_audio(pcm)
                self._position_ms = position + round(BLOCK_SECONDS * 1000)
                await asyncio.sleep(max(0.0, SHORTEST_BLOCK_INTERVAL - (loop.time() - sent_at)))
            elif self._finishing:
                break
            else:
                self._arrived.clear()
                try:
                    await asyncio.wait_for(self._arrived.wait(), KEEP_ALIVE_SECONDS)
                except TimeoutError:
                    await session.keep_alive()
        await session.finish()

    async def _receive(self, session: StreamingSession) -> None:
        async for text in session.events():
            self._failures = 0  # It is working, so a later drop starts its retries afresh.
            start = self._base_ms + text.start_ms if text.start_ms is not None else self._last_final_ms
            end = self._base_ms + text.end_ms if text.end_ms is not None else self._position_ms
            end = max(end, start + 1)
            if text.is_final:
                self._last_final_ms = end
            # A new connection starts its speaker numbers again, so "1" may then be somebody else.
            speaker = f"{self._connection}:{text.speaker}" if text.speaker else None
            self._on_text(LiveText(text.text, text.is_final, start, end, speaker))
