"""HTTP behaviour shared by the adapters: retries, safe error messages and response reading."""
from __future__ import annotations

import asyncio
import logging
import random
import re
import ssl
import time
from collections.abc import AsyncIterator, Callable
from contextlib import nullcontext
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO

import httpx

from app.providers.base import ProviderError, StreamingSession

logger = logging.getLogger("trivim.providers")

MAX_RETRIES = 2
MAX_RETRY_WAIT_SECONDS = 60
POLL_SECONDS = 3
MAX_POLL_SECONDS = 3 * 60 * 60
TIMEOUT = httpx.Timeout(connect=15, write=120, read=600, pool=15)
CONTENT_TYPES = {
    ".flac": "audio/flac", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".wav": "audio/wav",
}
# code: (message, retryable)
MESSAGES = {
    "PROVIDER_CREDENTIALS_INVALID": ("{name} rejected the {credential}. Check it in Providers.", False),
    "PROVIDER_BILLING": ("Your {name} account has no available credit or has reached its spending limit. Check billing on {name}, then try again.", False),
    "PROVIDER_ACCESS_DENIED": ("{name} refused access. Check the {credential}'s permissions and that {name} is available in your region.", False),
    "PROVIDER_MODEL_UNAVAILABLE": ("This {name} account cannot use {model}. Check the {credential}'s project and permissions.", False),
    "PROVIDER_FILE_TOO_LARGE": ("{name} said the audio is too large.", False),
    "PROVIDER_RATE_LIMITED": ("{name} is limiting requests from your account. Wait a few minutes and try again.", True),
    "PROVIDER_SERVER_ERROR": ("{name} is having problems right now. Try again in a few minutes.", True),
    "PROVIDER_LANGUAGE_REJECTED": ("{name} does not accept the chosen language. Use automatic detection instead.", False),
    "PROVIDER_REQUEST_REJECTED": ("{name} could not process this audio. The file may be damaged or have no usable sound.", False),
    "PROVIDER_BAD_RESPONSE": ("{name} sent a response Trivim could not read. Nothing was saved.", True),
    "PROVIDER_UNREACHABLE": ("Trivim could not reach {name}. Check your internet connection and try again.", True),
    "PROVIDER_TIMEOUT": ("{name} took too long to answer. If you try again, you may be charged twice for this audio.", True),
    "PROVIDER_CONNECTION_LOST": ("The connection to {name} dropped. If you try again, you may be charged twice for this audio.", True),
    "PROVIDER_NO_LIVE": ("{name} cannot be used for live text in Trivim.", False),
}
STATUS_CODES = {
    401: "PROVIDER_CREDENTIALS_INVALID", 402: "PROVIDER_BILLING", 403: "PROVIDER_ACCESS_DENIED",
    404: "PROVIDER_MODEL_UNAVAILABLE", 413: "PROVIDER_FILE_TOO_LARGE", 429: "PROVIDER_RATE_LIMITED",
}


def code_for_status(status: int) -> str:
    return STATUS_CODES.get(status) or ("PROVIDER_SERVER_ERROR" if status >= 500 else "PROVIDER_REQUEST_REJECTED")


async def _read_chunks(audio: BinaryIO) -> AsyncIterator[bytes]:
    while chunk := audio.read(1 << 18):
        yield chunk


def raw_body(path: Path) -> Callable[[BinaryIO], dict[str, Any]]:
    """Send the file itself as the request body, with a known length."""
    headers = {"Content-Length": str(path.stat().st_size), "Content-Type": CONTENT_TYPES[path.suffix.lower()]}
    return lambda audio: {"content": _read_chunks(audio), "headers": headers}


def form_body(path: Path, field: str, fields: dict[str, Any]) -> Callable[[BinaryIO], dict[str, Any]]:
    """Send the file in a form, under a neutral name: the user's file name is not the provider's business."""
    suffix = path.suffix.lower()
    return lambda audio: {"data": fields, "files": {field: (f"audio{suffix}", audio, CONTENT_TYPES[suffix])}}


@lru_cache(maxsize=1)
def windows_trust() -> ssl.SSLContext:
    """Check certificates against Windows' own list. httpx brings a separate one, which lacks the certificates that
    antivirus programs and company networks install to inspect traffic, so uploads would fail there."""
    return ssl.create_default_context()


class HttpProvider:
    key: str
    name: str
    model: str
    base_url: str
    live_model: str | None = None
    live_sample_rate = 16_000
    credential_label = "API key"
    credential_testable = True

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport

    def headers(self, secret: str) -> dict[str, str]:
        raise NotImplementedError

    def classify(self, status: int, body: Any) -> str | None:
        """Name a failure from the provider's own error fields, or None to go by the HTTP status."""
        return None

    def check_credential(self, secret: str) -> str:
        secret = secret.strip()
        if not 20 <= len(secret) <= 512 or not secret.isascii() or not secret.isprintable() or " " in secret:
            raise ProviderError("CREDENTIAL_FORMAT", "That does not look like an API key. Copy the whole key and paste it again.")
        return secret

    async def open_stream(self, secret: str, language: str | None, diarize: bool = False) -> StreamingSession:
        raise self.error("PROVIDER_NO_LIVE")

    def error(self, code: str) -> ProviderError:
        message, retryable = MESSAGES[code]
        credential = "API key" if self.credential_label == "API key" else "service account key"
        return ProviderError(code, message.format(name=self.name, model=self.model, credential=credential), retryable)

    def map_error(self, response: httpx.Response) -> ProviderError:
        """Choose our own wording: provider messages can repeat part of the key."""
        status = response.status_code
        try:
            code = self.classify(status, response.json())
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            code = None
        code = code or code_for_status(status)
        logger.warning("provider=%s request failed status=%s code=%s", self.key, status, code)
        return self.error(code)

    def client(self, secret: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, headers=self.headers(secret), timeout=TIMEOUT, transport=self._transport, verify=windows_trust())

    async def send(
        self, client: httpx.AsyncClient, method: str, url: str,
        audio: Path | None = None, make: Callable[[BinaryIO], dict[str, Any]] | None = None,
        retries: int = MAX_RETRIES, **options: Any,
    ) -> httpx.Response:
        """Send, retrying only failures where the provider cannot have done the work already."""
        for attempt in range(retries + 1):
            response: httpx.Response | None = None
            try:
                # Reopened each time so that a retry sends the whole file.
                with audio.open("rb") if audio else nullcontext() as opened:
                    body = make(opened) if make and opened else {}
                    response = await client.request(method, url, **options, **body)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                error = self.error("PROVIDER_UNREACHABLE")
            except httpx.TimeoutException:
                raise self.error("PROVIDER_TIMEOUT") from None
            except httpx.HTTPError:
                raise self.error("PROVIDER_CONNECTION_LOST") from None
            else:
                if response.is_success:
                    return response
                error = self.map_error(response)
            wait = _retry_wait(response, attempt)
            if not error.retryable or attempt == retries or wait > MAX_RETRY_WAIT_SECONDS:
                raise error
            await asyncio.sleep(wait)
        raise AssertionError("unreachable")

    async def check_with(self, secret: str, url: str) -> None:
        """Confirm the credential with one read-only request."""
        async with self.client(secret) as client:
            try:
                await self.send(client, "GET", url, retries=0, timeout=20)
            except ProviderError as error:
                # Nothing was sent that could be billed, so the usual warning would mislead.
                raise self.error("PROVIDER_UNREACHABLE") if error.code in ("PROVIDER_TIMEOUT", "PROVIDER_CONNECTION_LOST") else error from None

    async def poll(self, client: httpx.AsyncClient, url: str) -> AsyncIterator[dict[str, Any]]:
        deadline = time.monotonic() + MAX_POLL_SECONDS
        while time.monotonic() < deadline:
            await asyncio.sleep(POLL_SECONDS)
            yield self.read(await self.send(client, "GET", url), dict)
        raise self.error("PROVIDER_TIMEOUT")

    async def discard(self, client: httpx.AsyncClient, url: str) -> None:
        """Best effort: remove the provider's copy once the result is here or no longer wanted."""
        try:
            response = await client.delete(url, timeout=10)
            removed = response.is_success
        except httpx.HTTPError:
            removed = False
        if not removed:
            logger.info("provider=%s could not confirm removal of the remote copy", self.key)

    def read(self, source: httpx.Response | dict[str, Any], parse: Callable[[Any], Any]) -> Any:
        try:
            return parse(source.json() if isinstance(source, httpx.Response) else source)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            raise self.error("PROVIDER_BAD_RESPONSE") from None


def _retry_wait(response: httpx.Response | None, attempt: int) -> float:
    header = response.headers.get("retry-after", "") if response is not None else ""
    if re.fullmatch(r"\d+(\.\d+)?", header):
        return float(header)
    return 2.0**attempt + random.random()


def text_of(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("expected text")
    return value.strip()
