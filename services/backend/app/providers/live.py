"""WebSocket behaviour shared by the live adapters."""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any, Self

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from app.providers.base import LiveText, ProviderError
from app.providers.http import HttpProvider, code_for_status

# websockets logs every frame, including the authorization header, at debug level.
logging.getLogger("websockets").setLevel(logging.WARNING)


class LiveSession:
    """One provider connection. Subclasses translate its messages."""

    def __init__(self, provider: HttpProvider, socket: ClientConnection):
        self._provider = provider
        self._socket = socket
        self._finishing = False

    @classmethod
    async def open(cls, provider: HttpProvider, url: str, headers: dict[str, str]) -> Self:
        try:
            socket = await connect(url, additional_headers=headers, open_timeout=15, close_timeout=3, max_size=2**22)
        except InvalidStatus as error:
            raise provider.error(code_for_status(error.response.status_code)) from None
        except (OSError, TimeoutError, InvalidHandshake):
            raise provider.error("PROVIDER_UNREACHABLE") from None
        return cls(provider, socket)

    def _lost(self) -> ProviderError:
        # 1008 is "policy violation", which these services use for a refused credential.
        return self._provider.error("PROVIDER_CREDENTIALS_INVALID" if self._socket.close_code == 1008 else "PROVIDER_CONNECTION_LOST")

    async def _send(self, message: bytes | dict[str, Any]) -> None:
        try:
            await self._socket.send(message if isinstance(message, bytes) else json.dumps(message))
        except ConnectionClosed:
            raise self._lost() from None

    async def _messages(self) -> AsyncIterator[dict[str, Any]]:
        """Yield messages until the connection closes, which is only expected while finishing."""
        try:
            async for raw in self._socket:
                if isinstance(raw, str):
                    yield json.loads(raw)
        except ConnectionClosed:
            pass
        except ValueError:
            raise self._provider.error("PROVIDER_BAD_RESPONSE") from None
        if not self._finishing:
            raise self._lost()

    async def send_audio(self, pcm: bytes) -> None:
        await self._send(pcm)

    async def keep_alive(self) -> None:
        """WebSocket pings are enough for most services."""

    async def events(self) -> AsyncIterator[LiveText]:
        async for message in self._messages():
            try:
                heard = await self._translate(message)
            except (KeyError, TypeError, ValueError, IndexError, AttributeError):
                raise self._provider.error("PROVIDER_BAD_RESPONSE") from None
            for text in heard if isinstance(heard, list) else [heard] if heard else []:
                yield text

    async def _translate(self, message: dict[str, Any]) -> LiveText | list[LiveText] | None:
        raise NotImplementedError

    async def finish(self) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        await self._socket.close()
